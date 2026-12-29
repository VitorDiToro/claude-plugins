#!/usr/bin/env bash
# Rebuild this document. Works on its own: edit a .tex, .dot or .drawio file, then run it.
#
# Usage: bash build.sh
#   LaTeX document (*.tex in this folder):   exports diagrams to PDF and compiles <name>.pdf
#   Markdown document (*.md in this folder): exports diagrams to SVG; makes no PDF
#        bash build.sh --check latex|markdown [drawio]
#   Lists the tools that are missing for such a document, and builds nothing. Exit: 0 all found, 1 something is missing
# Exit:  0 ok, 1 LaTeX error, 2 diagram error, 3 no LaTeX engine
# Env:   DOC_ENGINE=latexmk|tectonic|none, DOC_DRAWIO=<draw.io app>|none, DOC_CHROME=<browser>|none,
#        DOC_EXPORT_SECONDS=<time limit for one draw.io export, 45>
set -uo pipefail

fail() { local code=$1; shift; printf 'error: %s\n' "$*" >&2; exit "$code"; }

# --- Tools ------------------------------------------------------------------
first_command() {
  local c
  for c in "$@"; do command -v "$c" >/dev/null && { echo "$c"; return 0; }; done
  return 1
}
drawio_app=${DOC_DRAWIO:-$(first_command drawio draw.io /Applications/draw.io.app/Contents/MacOS/draw.io)}
browser=${DOC_CHROME:-$(first_command google-chrome google-chrome-stable chromium chromium-browser microsoft-edge \
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")}
usable() { [ -n "$1" ] && [ "$1" != none ]; }

find_tectonic() { command -v tectonic || { [ -x "$HOME/.local/bin/tectonic" ] && echo "$HOME/.local/bin/tectonic"; }; }
engine=${DOC_ENGINE:-}
if [ -z "$engine" ]; then
  if command -v latexmk >/dev/null && command -v xelatex >/dev/null; then engine=latexmk
  elif find_tectonic >/dev/null; then engine=tectonic
  else engine=none; fi
fi

if [ "${1:-}" = --check ]; then
  missing=0
  need() { echo "missing $*"; missing=1; }
  command -v dot >/dev/null || need "graphviz: the command dot, for the diagrams"
  [ "${2:-latex}" = latex ] && [ "$engine" = none ] && need "latex: latexmk with xelatex (TeX Live), or Tectonic"
  if [ "${3:-}" = drawio ]; then
    usable "$drawio_app" || usable "$browser" || need "drawio-export: the draw.io application, or Chrome with internet access"
    [ "${2:-latex}" = latex ] || command -v pdftocairo >/dev/null || need "poppler: the command pdftocairo, for draw.io diagrams in SVG"
  fi
  [ $missing -eq 0 ] && echo ok
  exit $missing
fi

cd "$(dirname "${BASH_SOURCE[0]}")" || exit 2

shopt -s nullglob
tex=(*.tex)
md=(*.md)
if [ ${#tex[@]} -eq 1 ]; then
  main=${tex[0]%.tex}; format=pdf
elif [ ${#tex[@]} -eq 0 ] && [ ${#md[@]} -eq 1 ]; then
  main=${md[0]%.md}; format=svg
else
  fail 1 "expected exactly one .tex or .md file in $PWD"
fi
mkdir -p .build

# --- Diagrams ---------------------------------------------------------------
# X.drawio, when present, is the source of diagram X. X.dot is then only a fallback.
# .build/source-X has the source and the checksum that the image of X was made from. Dates are not enough: an older file
# can come back, and a deleted .drawio leaves its image.
signature() { printf '%s %s' "$1" "$(cksum <"$1")"; }
fresh() { [ -e "$2" ] && [ "$(cat ".build/source-$name" 2>/dev/null)" = "$(signature "$1")" ]; }
exported() { signature "$1" >".build/source-$name"; }

for record in .build/source-*; do
  name=${record#.build/source-}
  if [ ! -e "diagrams/$name.drawio" ] && [ ! -e "diagrams/$name.dot" ]; then
    rm -f "diagrams/$name.$format" "$record"
    echo "WARNING diagram-without-source $name: its .dot and .drawio files are gone, removed the old image"
  fi
done

# Runs a program with a time limit. It never stays open, also when this script is stopped.
work='' child=''
stop_child() {
  [ -n "$child" ] || return 0
  kill -- "-$child" 2>/dev/null && sleep 0.2 && kill -9 -- "-$child" 2>/dev/null
  { wait "$child"; } 2>/dev/null
  child=''
}
clean_up() { stop_child; [ -z "$work" ] || rm -rf "$work"; work=''; }
trap clean_up EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

limited() {  # LOG COMMAND...: exit code of the command, or 124 when it takes too long
  local log=$1 ticks=$((${DOC_EXPORT_SECONDS:-45} * 5)) code
  shift
  set -m   # its own process group, so that its children stop too
  "$@" >"$log" 2>&1 </dev/null &
  child=$!
  set +m
  while kill -0 "$child" 2>/dev/null; do
    [ $ticks -gt 0 ] || { stop_child; return 124; }
    ticks=$((ticks - 1))
    sleep 0.2
  done
  wait "$child"; code=$?
  child=''
  return $code
}

export_dot() {  # SRC OUT
  command -v dot >/dev/null || fail 2 "Graphviz is not installed, cannot export $1"
  if ! dot "-T$format" "$1" -o ".build/out.$format" 2>.build/dot.log; then
    cat .build/dot.log >&2
    fail 2 "could not export $1"
  fi
  mv ".build/out.$format" "$2"
}

# draw.io to vector PDF, with the desktop app or with a headless browser and the official viewer.
drawio_to_pdf() {  # SRC PDF
  local ok
  rm -f "$2"
  if usable "$drawio_app"; then
    limited .build/drawio.log "$drawio_app" -x -f pdf --crop -o "$2" "$1"; ok=$?
    [ $ok -eq 0 ] && [ -s "$2" ] && return 0
    [ $ok -eq 124 ] && drawio_app=none
  fi
  usable "$browser" || return 1
  # A short folder: the browser fails when the path of its socket is long, and "#" is special in a file URL.
  work=$(mktemp -d /tmp/drawio.XXXXXX 2>/dev/null || mktemp -d) || return 1
  python3 - "$1" "$work/viewer.html" <<'PY' || { clean_up; return 1; }
import html, json, pathlib, sys
xml = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
config = {"xml": xml, "nav": False, "resize": True, "toolbar": None, "lightbox": False, "highlight": "none"}
pathlib.Path(sys.argv[2]).write_text("""<!DOCTYPE html><html><head><meta charset="utf-8"><title>drawio-export-failed</title>
<style>*{margin:0;padding:0}body{background:#fff}</style></head><body>
<div class="mxgraph" data-mxgraph="%s"></div>
<script src="https://viewer.diagrams.net/js/viewer-static.min.js"></script>
<script>(function poll() {
  var host = document.querySelector('.mxgraph');
  if (!host.querySelector('svg')) return setTimeout(poll, 100);
  var box = host.getBoundingClientRect(), page = document.createElement('style');
  page.textContent = '@page{size:' + Math.ceil(box.width + 2) + 'px ' + Math.ceil(box.height + 2) + 'px;margin:0}';
  document.head.appendChild(page);
  document.title = 'drawio-export-ok';
})();</script></body></html>""" % html.escape(json.dumps(config), quote=True), encoding="utf-8")
PY
  limited .build/browser.log env TMPDIR="$work" "$browser" --headless --disable-gpu --user-data-dir="$work/browser" \
    --no-pdf-header-footer --virtual-time-budget=20000 --print-to-pdf="$work/out.pdf" "file://$work/viewer.html"
  if [ $? -eq 124 ]; then
    echo "note: the browser did not answer in time (no access to viewer.diagrams.net?), not used again in this build" >&2
    browser=none
  fi
  # Offline, the browser still exits 0 and prints a blank page. Only the title proves it drew something.
  grep -aqs '/Title (drawio-export-ok)' "$work/out.pdf" && cp "$work/out.pdf" "$2"
  ok=$?
  clean_up
  return "$ok"
}

# Exit 0 when the manifest proves that this .drawio is exactly what was generated.
unedited() {
  python3 - "$1" <<'PY'
import hashlib, json, pathlib, sys
path = sys.argv[1]
try:
    sections = json.loads(pathlib.Path("manifest.json").read_text(encoding="utf-8"))["sections"].values()
except (OSError, ValueError, KeyError):
    sys.exit(1)
records = [s["outputs"][path] for s in sections if path in s.get("outputs", {})]
digest = hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
sys.exit(0 if records and all(r["sha256"] == digest and not r.get("user_edited") for r in records) else 1)
PY
}

for src in diagrams/*.drawio; do
  name=$(basename "$src" .drawio); out="diagrams/$name.$format"
  fresh "$src" "$out" && continue
  if drawio_to_pdf "$src" ".build/$name.pdf"; then
    if [ "$format" = svg ]; then
      command -v pdftocairo >/dev/null || fail 2 "pdftocairo (poppler) is not installed, cannot export $src to SVG"
      pdftocairo -svg ".build/$name.pdf" "$out" || fail 2 "could not export $src"
      rm -f ".build/$name.pdf"
    else
      mv ".build/$name.pdf" "$out"
    fi
    exported "$src"
  elif [ -e "diagrams/$name.dot" ] && unedited "$src"; then
    export_dot "diagrams/$name.dot" "$out"
    exported "diagrams/$name.dot"   # not the .drawio: the next build tries it again
    echo "WARNING drawio-fallback $name: no draw.io export available, used the Graphviz version of the same diagram"
  else
    rm -f ".build/$name.pdf"
    fail 2 "could not export $src. Install the draw.io app, or use Chrome with internet access. The old image was not reused."
  fi
done

for src in diagrams/*.dot; do
  name=$(basename "$src" .dot); out="diagrams/$name.$format"
  [ -e "diagrams/$name.drawio" ] && continue
  fresh "$src" "$out" && continue
  export_dot "$src" "$out"
  exported "$src"
done

if [ "$format" = svg ]; then
  echo "diagrams exported for $main.md"
  exit 0
fi

# --- LaTeX ------------------------------------------------------------------
log=.build/engine.log
case "$engine" in
  latexmk)
    latexmk -xelatex -interaction=nonstopmode -halt-on-error -file-line-error -outdir=.build "$main.tex" >"$log" 2>&1 ;;
  tectonic)
    bin=$(find_tectonic) || fail 3 "Tectonic not found"
    "$bin" --keep-logs --outdir .build "$main.tex" >"$log" 2>&1 ;;
  *) fail 3 "no LaTeX engine found (TeX Live with latexmk and xelatex, or Tectonic)" ;;
esac
status=$?

if [ $status -ne 0 ]; then
  # The engine log names the file and line; the TeX log shows the offending text ("l.12 ...").
  grep -hE '^(!|error: .*:[0-9]+:|[^ ]+\.(tex|sty):[0-9]+:|l\.[0-9]+ )' "$log" ".build/$main.log" 2>/dev/null | head -20 >&2
  [ -e "$main.pdf" ] && echo "note: $main.pdf is from an earlier build" >&2
  fail 1 "LaTeX failed, full log in $PWD/$log"
fi
mv ".build/$main.pdf" "$main.pdf"

# --- Warnings worth fixing --------------------------------------------------
awk '
  # A paragraph can end after its file does, so the last section file stays current.
  /^PDFILE sections\//  { file = $2 }
  /^Overfull \\[hv]box/ { size = $0; sub(/.*\(/, "", size); pts = size + 0
                          if (pts > 10) print "WARNING overfull " pts "pt in " (file ? file : "the main file") ": " $0 }
  /^Missing character:/ { print "WARNING missing-character in " (file ? file : "the main file") ": " $0 }
  /LaTeX Warning: (Reference|Citation) .* undefined/ { print "WARNING undefined-reference " $0 }
' ".build/$main.log" | sort -u

echo "$PWD/$main.pdf"
