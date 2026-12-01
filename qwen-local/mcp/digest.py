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

Tokens are counted as the server counts them: the material's characters per
token are measured with the server's tokenizer (``client.tokenize``) and parts
are sized from that, with a safety margin; a server without that endpoint
falls back to ``files.estimate_tokens``. Material needing more than
``cfg.max_parts`` parts raises :class:`TooLarge` before any model request. A
part the server still refuses as too long for its context is split in two and
sent again; if that takes more than ``cfg.max_parts`` parts, :class:`TooLarge`
is raised. Any other model failure, in any part, raises
:class:`ModelUnavailable` and nothing partial is returned; a reply with no
text for material that has some raises :class:`EmptyReply`, its subclass. A
cancelled call raises :class:`Cancelled`.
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
# Added to every request's max_tokens with ``think``: the reasoning counts
# against max_tokens. A part (72K tokens at most) plus 16K of answer plus this
# still fits a 128K context.
THINK_ALLOWANCE = 8192

# Measuring the material with the server's tokenizer (``client.tokenize``).
MEASURE_WHOLE_MAX = 1_000_000  # characters measured in one request (1 MB)
MEASURE_SAMPLE = 200_000  # characters per sample of longer material
MEASURE_SAMPLES = 3  # evenly spaced samples of longer material
SAFETY_FACTOR = 0.9  # parts hold 90% of their tokens at the measured ratio

# Characters per token of the early size bound (:func:`char_bound`): more than
# any real text holds, so material over the bound is too large however it is
# counted, and is refused before it is copied, measured or numbered.
BOUND_CHARS_PER_TOKEN = 4


class ModelUnavailable(Exception):
    """The local model could not be reached, or failed partway: there is no result."""


class EmptyReply(ModelUnavailable):
    """The model answered with no text for material that has some: there is no result.

    Usually its reasoning (``think``) used the whole output budget. The
    model is up, so the plugin can still be used (without ``think``, or with a
    narrower request).
    """


class Cancelled(Exception):
    """The client cancelled the call."""


class TooLarge(Exception):
    """The material needs more parts than ``cfg.max_parts`` allows.

    ``parts_needed`` is the number of parts the material would take (at least)
    and ``est_tokens`` the estimated size of what would be sent (with the line
    numbers, for :func:`consolidate`), as measured with the server's tokenizer
    when it offers one.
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
    return _split(text, _char_budget(max_tokens), prefer_blank)


def _split(text, limit, prefer_blank):
    """:func:`split_parts` with a budget of ``limit`` characters per part."""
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


def _halve(first, chunk):
    """Split the part ``(first, chunk)`` in two: ``[(first, head), (number, tail)]``.

    The cut is the line boundary nearest the middle of ``chunk``, or the
    middle itself when ``chunk`` is a single line. ``chunk`` has at least two
    characters, so both halves have some.
    """
    middle = len(chunk) // 2
    before = chunk.rfind("\n", 0, middle)  # a newline ending a line before the middle
    after = chunk.find("\n", middle, len(chunk) - 1)  # one after it, not the last character
    cuts = [newline + 1 for newline in (before, after) if newline != -1]
    cut = min(cuts, key=lambda c: abs(c - middle)) if cuts else middle
    head, tail = chunk[:cut], chunk[cut:]
    return [(first, head), (first + head.count("\n"), tail)]


def _last_line(first, chunk):
    """Number of the last line ``chunk`` reaches, given its first line number."""
    newlines = chunk.count("\n")
    if chunk.endswith("\n"):
        newlines -= 1
    return first + max(newlines, 0)


def _max_parts(cfg):
    return max(cfg.max_parts, 1)


def char_bound(cfg):
    """Most characters material may have before it is refused unread.

    ``cfg.max_parts`` parts (at least 1) of ~80K tokens at
    :data:`BOUND_CHARS_PER_TOKEN` characters per token.
    """
    return _max_parts(cfg) * CONSOLIDATE_PART_TOKENS * BOUND_CHARS_PER_TOKEN


def _samples(text):
    """What of ``text`` to measure: all of it up to 1 MB, else three spaced samples."""
    if len(text) <= MEASURE_WHOLE_MAX:
        return [text]
    step = (len(text) - MEASURE_SAMPLE) // (MEASURE_SAMPLES - 1)
    return [text[k * step : k * step + MEASURE_SAMPLE] for k in range(MEASURE_SAMPLES)]


def _chars_per_token(text, cfg):
    """Characters per token of ``text`` by the server's tokenizer; ``None`` if unknown.

    ``None`` (an empty ``text``, or a server without ``/tokenize``) means
    sizing by ``files.estimate_tokens``. Raises :class:`ModelUnavailable` when
    the server cannot be reached.
    """
    chars = tokens = 0
    for sample in _samples(text) if text else []:
        try:
            count = client.tokenize(sample, base_url=cfg.base_url)
        except Exception as exc:  # the model server is down: as if the plugin did not exist
            raise ModelUnavailable("the local model server could not count tokens: {}".format(
                exc)) from exc
        if count is None:
            return None
        chars += len(sample)
        tokens += count
    return chars / tokens if tokens else None


def _part_chars(part_tokens, ratio):
    """Characters per part of ``part_tokens`` at ``ratio`` characters per token, less 10%."""
    if ratio is None:
        return _char_budget(part_tokens)
    return max(1, int(part_tokens * ratio * SAFETY_FACTOR))


def _tokens(text, ratio):
    """Tokens in ``text`` at ``ratio`` characters per token (``None``: the estimate)."""
    if ratio is None:
        return files.estimate_tokens(text)
    return round(len(text) / ratio)


def _plan(material, part_tokens, cfg, prefer_blank):
    """Measure ``material`` and split it into parts; return ``(parts, ratio)``.

    Raises :class:`TooLarge` above ``cfg.max_parts`` parts (at least 1), and
    :class:`ModelUnavailable` when the server cannot be reached.
    """
    ratio = _chars_per_token(material, cfg)
    parts = _split(material, _part_chars(part_tokens, ratio), prefer_blank) or [(1, material)]
    if len(parts) > _max_parts(cfg):
        raise TooLarge(len(parts), _tokens(material, ratio))
    return parts, ratio


def check_transform(text, *, cfg, part_tokens=TRANSFORM_PART_TOKENS):
    """Measure ``text`` as :func:`transform` does; return how many parts it takes.

    Raises :class:`TooLarge` when :func:`transform` would refuse it, and
    :class:`ModelUnavailable` when the server cannot be reached.
    """
    return len(_plan(text, part_tokens, cfg, prefer_blank=True)[0])


# --------------------------------------------------------------------------- #
# Model calls                                                                 #
# --------------------------------------------------------------------------- #
def _limit(max_tokens, think):
    """``max_tokens`` for a request, with :data:`THINK_ALLOWANCE` added when ``think``."""
    return max_tokens + THINK_ALLOWANCE if think else max_tokens


def _ask(system, user, *, cfg, think, max_tokens, cancel, allow_empty=False):
    """Send one request to the model; return ``(text, finish_reason)``.

    Raises :class:`Cancelled` if ``cancel`` is set before or during the
    request, ``client.QwenContextExceeded`` if the server refuses it as too
    long for its context, :class:`EmptyReply` when the reply has no text (no
    ``content``, or only whitespace) unless ``allow_empty`` (the material
    itself is blank), and :class:`ModelUnavailable` on any other failure.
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
    except client.QwenContextExceeded:
        raise  # the caller splits the part, or gives up with TooLarge
    except Exception as exc:  # any model error means "behave as if the plugin did not exist"
        raise ModelUnavailable("the local model request failed: {}".format(exc)) from exc
    message = reply.get("message") if isinstance(reply, dict) else None
    if not isinstance(message, dict):
        raise ModelUnavailable("the local model sent a reply without a message")
    text = message.get("content")
    text = "" if text is None else text  # no content at all counts as empty
    if not isinstance(text, str):
        raise ModelUnavailable("the local model sent a reply whose content is not text")
    if not text.strip() and not allow_empty:
        raise EmptyReply("the local model returned an empty answer (finish_reason {})".format(
            reply.get("finish_reason")))
    return text, reply.get("finish_reason")


def _cut_short(what, max_tokens):
    return "{} hit the {}-token output limit and may be cut short".format(what, max_tokens)


def _send_parts(parts, send, *, cfg, est_tokens):
    """Call ``send(k, total, first, chunk)`` for each part in order; return the parts done.

    Returns ``[(first, chunk, result), ...]``. A part the server refuses as
    too long for its context is split in two and both halves are sent in its
    place, recursively; ``total`` counts the parts as they stand. Raises
    :class:`TooLarge` (with ``est_tokens``) when that would take more than
    ``cfg.max_parts`` parts.
    """
    pending = parts[::-1]  # a stack: the next part is the last
    done = []
    while pending:
        first, chunk = pending.pop()
        total = len(done) + 1 + len(pending)
        try:
            result = send(len(done) + 1, total, first, chunk)
        except client.QwenContextExceeded as exc:
            if total + 1 > _max_parts(cfg) or len(chunk) < 2:
                raise TooLarge(total + 1, est_tokens) from exc
            pending.extend(_halve(first, chunk)[::-1])
            continue
        done.append((first, chunk, result))
    return done


def _where(k, total, first, chunk):
    """The label of part ``k`` of ``total``: its place and the lines it covers."""
    lines = "lines {}-{}".format(first, _last_line(first, chunk))
    return lines if total == 1 else "part {} of {}, {}".format(k, total, lines)


def consolidate(text, instruction, *, cfg, think=False, long_output=False,
                part_tokens=CONSOLIDATE_PART_TOKENS, cancel=None):
    """Have the model do ``instruction`` over ``text`` and return one answer.

    The lines are numbered (``L123: ``), measured and split into parts of
    ``part_tokens``. Every part gets the same instruction; with more than one
    part, a final request combines the partial answers, labelled with their
    line ranges. ``long_output`` (the answer goes to a file) applies to the
    request whose answer is the result, the single part's or the final
    join's: its prompt asks for the full text instead of a brief one, and its
    output limit is raised. The per-part requests of a multi-part run keep the
    concise prompt and the normal limit, so the partial answers fit together
    in the final request's context. With ``think``, every request's limit gets
    :data:`THINK_ALLOWANCE` more.

    Returns ``{"text", "parts", "warnings"}``; ``warnings`` notes any answer
    that hit the output limit. Raises :class:`TooLarge` (before any model
    request, or when parts the server refuses cannot be split within
    ``cfg.max_parts``, or the final join does not fit),
    :class:`ModelUnavailable` or :class:`Cancelled`.
    """
    material = number_lines(text)
    parts, ratio = _plan(material, part_tokens, cfg, prefer_blank=False)
    concise = (CONSOLIDATE_SYSTEM + BRIEF_RULE, _limit(CONSOLIDATE_MAX_TOKENS, think))
    full = (CONSOLIDATE_SYSTEM + LONG_RULE, _limit(LONG_OUTPUT_MAX_TOKENS, think))
    final_system, final_limit = full if long_output else concise
    ask = dict(cfg=cfg, think=think, cancel=cancel)

    def read(k, total, first, chunk):
        system, limit = (final_system, final_limit) if total == 1 else concise
        where = _where(k, total, first, chunk)
        user = "Instruction:\n{}\n\nMaterial ({}):\n{}".format(instruction, where, chunk)
        return _ask(system, user, max_tokens=limit, **ask)

    est_tokens = _tokens(material, ratio)
    done = _send_parts(parts, read, cfg=cfg, est_tokens=est_tokens)
    total = len(done)
    part_limit = final_limit if total == 1 else concise[1]
    warnings = [
        _cut_short("the answer" if total == 1 else "part {} of {}".format(k, total), part_limit)
        for k, (_, _, (_, finish)) in enumerate(done, 1)
        if finish == "length"
    ]
    if total == 1:
        return {"text": done[0][2][0], "parts": 1, "warnings": warnings}

    # Every partial answer has text (an empty one raised EmptyReply), so the
    # reduce never reads "nothing found" into a part the model did not answer.
    sections = "\n\n".join(
        "Answer for {}:\n{}".format(_where(k, total, first, chunk), answer)
        for k, (first, chunk, (answer, _)) in enumerate(done, 1)
    )
    user = "Instruction:\n{}\n\n{}\n\n{}".format(
        instruction, REDUCE_INTRO.format(total=total), sections
    )
    try:
        final, finish = _ask(final_system, user, max_tokens=final_limit, **ask)
    except client.QwenContextExceeded as exc:
        raise TooLarge(total, est_tokens) from exc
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

    The un-numbered text is measured and split into parts of ``part_tokens``,
    cut after a blank line when possible; each part is one request, and the
    outputs are concatenated in order, each keeping the line breaks around its
    source part. With ``think``, every request's limit gets
    :data:`THINK_ALLOWANCE` more. A blank part may come back empty.

    Returns ``{"text", "parts", "warnings"}``; ``warnings`` notes any part
    that hit the output limit. Raises :class:`TooLarge` (before any model
    request, or when parts the server refuses cannot be split within
    ``cfg.max_parts``), :class:`ModelUnavailable` or :class:`Cancelled`.
    """
    parts, ratio = _plan(text, part_tokens, cfg, prefer_blank=True)

    def rewrite(k, total, first, chunk):
        where = "" if total == 1 else " (part {} of {})".format(k, total)
        user = "Instruction:\n{}\n\nText{}:\n{}".format(instruction, where, chunk)
        max_tokens = _limit(min(2 * _tokens(chunk, ratio) + 1024, TRANSFORM_MAX_TOKENS), think)
        output, finish = _ask(
            TRANSFORM_SYSTEM, user, cfg=cfg, think=think, max_tokens=max_tokens, cancel=cancel,
            allow_empty=not chunk.strip(),
        )
        return output, finish, max_tokens

    done = _send_parts(parts, rewrite, cfg=cfg, est_tokens=_tokens(text, ratio))
    total = len(done)
    warnings = [
        _cut_short("the output" if total == 1 else "part {} of {}".format(k, total), max_tokens)
        for k, (_, _, (_, finish, max_tokens)) in enumerate(done, 1)
        if finish == "length"
    ]
    text = "".join(_keep_edges(output, chunk) for _, chunk, (output, _, _) in done)
    return {"text": text, "parts": total, "warnings": warnings}
