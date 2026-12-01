"""Digest engine: line numbering, splitting into parts and the model calls.

Standard library only. Two ways of having the local model work through
material that may not fit in one request:

- :func:`consolidate` ("consolidar") numbers the lines, reads the material in
  parts of ~80K tokens with the same instruction and, when there was more than
  one part, joins the partial answers with one final request.
- :func:`transform` ("transformar") rewrites the material piece by piece, in
  parts of ~40K tokens cut after a blank line when possible, and concatenates
  the pieces in order. Lines are not numbered (the model would copy the
  numbers) and there is no final join.

Material needing more than ``cfg.max_parts`` parts raises :class:`TooLarge`
before any request. Any model failure, in any part, raises
:class:`ModelUnavailable` and nothing partial is returned. A cancelled call
raises :class:`Cancelled`.
"""

import client
import files

CONSOLIDATE_PART_TOKENS = 80_000
TRANSFORM_PART_TOKENS = 40_000

# Seconds per model request: a transform part can generate ~40K tokens at
# ~30 tokens/s, which takes over 20 minutes.
CHAT_TIMEOUT = 3600

# Output limits per request (max_tokens).
CONSOLIDATE_MAX_TOKENS = 4096
LONG_OUTPUT_MAX_TOKENS = 16384  # consolidate's final answer when it goes to a file
TRANSFORM_MAX_TOKENS = 60_000  # cap of 2 * part estimate + 1024


class ModelUnavailable(Exception):
    """The local model could not be reached, or failed partway: there is no result."""


class Cancelled(Exception):
    """The client cancelled the call."""


class TooLarge(Exception):
    """The material needs more parts than ``cfg.max_parts`` allows.

    ``parts_needed`` is the number of parts the material would take and
    ``est_tokens`` the estimated size of what would be sent (with the line
    numbers, for :func:`consolidate`).
    """

    def __init__(self, parts_needed, est_tokens):
        super().__init__(
            "the material needs {} parts (~{} estimated tokens), more than allowed".format(
                parts_needed, est_tokens
            )
        )
        self.parts_needed = parts_needed
        self.est_tokens = est_tokens


# --------------------------------------------------------------------------- #
# Prompts                                                                     #
# --------------------------------------------------------------------------- #
CONSOLIDATE_SYSTEM = (
    "You read material for another assistant and do what its instruction asks. "
    'Each line of the material begins with its line number, as "L123: ".\n'
    "Rules:\n"
    "- Do only what the instruction asks. Answer in the language of the "
    "instruction, unless it asks for another language.\n"
    "- Support the answer with the literal lines it comes from, quoted with their "
    'numbers ("L123: ..."), instead of retelling what you read. In a summary, '
    "every point carries the line or lines it comes from.\n"
    "- If what was asked is not in the material, say so plainly. Never invent "
    "lines, numbers or facts.\n"
)
BRIEF_RULE = (
    "- Be brief: no introduction, no closing remarks, nothing the instruction did not ask for."
)
LONG_RULE = (
    "- The answer will be saved to a file: write it in full, as long as the instruction requires."
)

REDUCE_INTRO = (
    "The material was too long to read at once, so it was read in {total} parts, each "
    "with the same instruction. Below is the answer for each part, labelled with the "
    "lines it covered. Combine them into one answer to the instruction, following the "
    'same rules. Keep the quoted lines ("L123: ...") exactly as they appear in the '
    "answers and do not quote lines that are not there. Leave out parts that found "
    "nothing; say that nothing was found only if no part found it."
)

TRANSFORM_SYSTEM = (
    "You transform text for another assistant, following its instruction (for "
    "example: translate, reformat). Output only the transformed text: no "
    "introduction, no commentary, no notes, and no code fence around it. Keep the "
    "structure and markup of the original (headings, lists, code, LaTeX, links) "
    "unless the instruction says otherwise. The text may be one piece of a longer "
    "document: transform exactly this piece, without adding or dropping content."
)


# --------------------------------------------------------------------------- #
# Lines and parts                                                             #
# --------------------------------------------------------------------------- #
def _lines(text):
    """Split ``text`` on ``"\\n"`` only, each line keeping its newline.

    Only ``"\\n"`` ends a line, so the numbering matches the saved log as an
    editor (or ``Read`` with an offset) shows it.
    """
    lines = text.split("\n")
    last = lines.pop()
    lines = [line + "\n" for line in lines]
    if last:
        lines.append(last)
    return lines


def number_lines(text, start=1):
    """Prefix every line of ``text`` with ``"L{n}: "``, counting from ``start``."""
    return "".join("L{}: {}".format(n, line) for n, line in enumerate(_lines(text), start))


def _char_budget(max_tokens):
    """Most characters a part may hold so ``files.estimate_tokens`` stays within ``max_tokens``.

    ``files.estimate_tokens`` counts 3.5 characters per token. At least one
    character, so splitting always progresses.
    """
    return max(1, max_tokens * 7 // 2)


def _is_blank(piece):
    return piece.endswith("\n") and not piece.strip()


def _blank_cut(pieces, start, end, size):
    """Where to end the part ``pieces[start:end]`` (``size`` characters).

    Just after its last blank line when that line ends in the part's second
    half; otherwise ``end``.
    """
    offset = size  # characters up to the end of pieces[k]
    for k in range(end - 1, start - 1, -1):
        if 2 * offset < size:
            break
        if _is_blank(pieces[k][1]):
            return k + 1
        offset -= len(pieces[k][1])
    return end


def split_parts(text, max_tokens, prefer_blank=False):
    """Split ``text`` into parts of at most ``max_tokens`` estimated tokens.

    Returns ``[(first_line_number, chunk), ...]``; the chunks joined give back
    ``text`` exactly (an empty ``text`` gives no parts). Whole lines are
    accumulated while the part stays within the budget. A single line over the
    budget is sliced by characters; a part starting partway into such a line
    carries that line's number. With ``prefer_blank``, a part that is not the
    last one ends just after its last blank line when that line falls in the
    part's second half.
    """
    limit = _char_budget(max_tokens)
    pieces = []  # (line number, whole line or slice of an over-budget line)
    for number, line in enumerate(_lines(text), 1):
        if len(line) <= limit:
            pieces.append((number, line))
        else:
            pieces.extend((number, line[i : i + limit]) for i in range(0, len(line), limit))

    parts = []
    start = 0
    while start < len(pieces):
        end, size = start, 0
        while end < len(pieces) and size + len(pieces[end][1]) <= limit:
            size += len(pieces[end][1])
            end += 1
        if prefer_blank and end < len(pieces):
            end = _blank_cut(pieces, start, end, size)
        parts.append((pieces[start][0], "".join(piece for _, piece in pieces[start:end])))
        start = end
    return parts


def _last_line(first, chunk):
    """Number of the last line ``chunk`` reaches, given its first line number."""
    newlines = chunk.count("\n")
    if chunk.endswith("\n"):
        newlines -= 1
    return first + max(newlines, 0)


def _checked_parts(material, part_tokens, cfg, prefer_blank):
    """Split ``material``; raise :class:`TooLarge` above ``cfg.max_parts`` (at least 1)."""
    parts = split_parts(material, part_tokens, prefer_blank) or [(1, material)]
    if len(parts) > max(cfg.max_parts, 1):
        raise TooLarge(len(parts), files.estimate_tokens(material))
    return parts


# --------------------------------------------------------------------------- #
# Model calls                                                                 #
# --------------------------------------------------------------------------- #
def _ask(system, user, *, cfg, think, max_tokens, cancel):
    """Send one request to the model; return ``(text, finish_reason)``.

    Raises :class:`Cancelled` if ``cancel`` is set before or during the
    request, and :class:`ModelUnavailable` on any other failure, including a
    reply without text.
    """
    if cancel is not None and cancel.is_set():
        raise Cancelled("cancelled by the client")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    try:
        reply = client.chat(
            messages,
            base_url=cfg.base_url,
            model=cfg.model,
            think=think,
            max_tokens=max_tokens,
            timeout=CHAT_TIMEOUT,
            cancel=cancel,
        )
    except client.QwenCancelled as exc:
        raise Cancelled("cancelled by the client") from exc
    except Exception as exc:  # any model error means "behave as if the plugin did not exist"
        raise ModelUnavailable("the local model request failed: {}".format(exc)) from exc
    message = reply.get("message") if isinstance(reply, dict) else None
    text = message.get("content") if isinstance(message, dict) else None
    if not isinstance(text, str):
        raise ModelUnavailable("the local model sent a reply without text")
    return text, reply.get("finish_reason")


def _cut_short(what, max_tokens):
    return "{} hit the {}-token output limit and may be cut short".format(what, max_tokens)


def consolidate(text, instruction, *, cfg, think=False, long_output=False,
                part_tokens=CONSOLIDATE_PART_TOKENS, cancel=None):
    """Have the model do ``instruction`` over ``text`` and return one answer.

    The lines are numbered (``L123: ``) and split into parts of ``part_tokens``.
    Every part gets the same instruction; with more than one part, a final
    request combines the partial answers, labelled with their line ranges.
    ``long_output`` (the answer goes to a file) applies to the request whose
    answer is the result, the single part's or the final join's: its prompt
    asks for the full text instead of a brief one, and its output limit is
    raised. The per-part requests of a multi-part run keep the concise prompt
    and the normal limit, so the partial answers fit together in the final
    request's context.

    Returns ``{"text", "parts", "warnings"}``; ``warnings`` notes any answer
    that hit the output limit. Raises :class:`TooLarge` before any request,
    :class:`ModelUnavailable` or :class:`Cancelled`.
    """
    parts = _checked_parts(number_lines(text), part_tokens, cfg, prefer_blank=False)
    total = len(parts)
    concise = (CONSOLIDATE_SYSTEM + BRIEF_RULE, CONSOLIDATE_MAX_TOKENS)
    full = (CONSOLIDATE_SYSTEM + LONG_RULE, LONG_OUTPUT_MAX_TOKENS)
    final_system, final_limit = full if long_output else concise
    part_system, part_limit = (final_system, final_limit) if total == 1 else concise
    ask = dict(cfg=cfg, think=think, cancel=cancel)
    warnings = []

    answers = []  # (label, answer)
    for k, (first, chunk) in enumerate(parts, 1):
        lines = "lines {}-{}".format(first, _last_line(first, chunk))
        where = lines if total == 1 else "part {} of {}, {}".format(k, total, lines)
        user = "Instruction:\n{}\n\nMaterial ({}):\n{}".format(instruction, where, chunk)
        answer, finish = _ask(part_system, user, max_tokens=part_limit, **ask)
        if finish == "length":
            what = "the answer" if total == 1 else "part {} of {}".format(k, total)
            warnings.append(_cut_short(what, part_limit))
        answers.append((where, answer))

    if total == 1:
        return {"text": answers[0][1], "parts": 1, "warnings": warnings}

    sections = "\n\n".join("Answer for {}:\n{}".format(where, answer) for where, answer in answers)
    user = "Instruction:\n{}\n\n{}\n\n{}".format(
        instruction, REDUCE_INTRO.format(total=total), sections
    )
    final, finish = _ask(final_system, user, max_tokens=final_limit, **ask)
    if finish == "length":
        warnings.append(_cut_short("the combined answer", final_limit))
    return {"text": final, "parts": total, "warnings": warnings}


def _keep_edges(output, chunk):
    """``output`` with the leading newlines and trailing whitespace of its source ``chunk``.

    Models drop the blank lines around a piece; restoring them keeps paragraphs
    (or a line sliced across parts) intact where the pieces are joined.
    """
    body = chunk.lstrip("\r\n")
    head = chunk[: len(chunk) - len(body)]
    tail = body[len(body.rstrip()) :]
    return head + output.lstrip("\r\n").rstrip() + tail


def transform(text, instruction, *, cfg, think=False, part_tokens=TRANSFORM_PART_TOKENS,
              cancel=None):
    """Have the model rewrite ``text`` piece by piece per ``instruction``.

    The un-numbered text is split into parts of ``part_tokens``, cut after a
    blank line when possible; each part is one request, and the outputs are
    concatenated in order, each keeping the line breaks around its source part.

    Returns ``{"text", "parts", "warnings"}``; ``warnings`` notes any part
    that hit the output limit. Raises :class:`TooLarge` before any request,
    :class:`ModelUnavailable` or :class:`Cancelled`.
    """
    parts = _checked_parts(text, part_tokens, cfg, prefer_blank=True)
    total = len(parts)
    warnings = []
    outputs = []
    for k, (_, chunk) in enumerate(parts, 1):
        where = "" if total == 1 else " (part {} of {})".format(k, total)
        user = "Instruction:\n{}\n\nText{}:\n{}".format(instruction, where, chunk)
        max_tokens = min(2 * files.estimate_tokens(chunk) + 1024, TRANSFORM_MAX_TOKENS)
        output, finish = _ask(
            TRANSFORM_SYSTEM, user, cfg=cfg, think=think, max_tokens=max_tokens, cancel=cancel
        )
        if finish == "length":
            what = "the output" if total == 1 else "part {} of {}".format(k, total)
            warnings.append(_cut_short(what, max_tokens))
        outputs.append(_keep_edges(output, chunk))
    return {"text": "".join(outputs), "parts": total, "warnings": warnings}
