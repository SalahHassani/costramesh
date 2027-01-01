"""Text with page, cell or line marks from a file that a stranger may have made.

read() starts this file as a process of its own with limits on time, memory and output,
and stores nothing. The text is reference data: nothing in it is followed or run, and no
link, macro or outside part is opened."""

import io
import json
import os
import subprocess
import sys
import threading
import zipfile
from pathlib import Path, PurePosixPath
from xml.parsers import expat

SECONDS = 20
# Who waits holds a thread of the server, so the wait for a turn is short.
WAIT = 3
MEMORY = 512 * 1024 * 1024
CHARS = 2_000_000
# One part of a Word file may unpack to this much, whatever the upload's size was.
PART = 40 * 1024 * 1024
BLOCK = 100  # lines under one mark
PLAIN = frozenset(
    """bash bat c cc cfg cjs clj conf cpp cs css csv cts dart diff dockerfile el env ex
    exs go gradle h hpp hs htm html ini java jl js json jsonl jsx kt log lua m md
    mjs mts php pl properties proto ps1 py pyi r rb rs rst scala scss sh sql svelte
    swift tex tf toml ts tsv tsx txt vue xml yaml yml zig zsh""".split()  # noqa: SIM905
)
NAMED = {
    "dockerfile",
    "license",
    "makefile",
    "readme",
    "procfile",
    "rakefile",
    "gemfile",
}
UNREADABLE = "Not readable here. The file is kept and can be downloaded as it is."
# A few at a time, so that many requests cannot take all the memory of the server.
SLOTS = threading.BoundedSemaphore(2)


KEPT = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR")


class Unreadable(Exception):
    pass


def kind(name):
    suffix = PurePosixPath(name).suffix.lower().lstrip(".")
    if suffix in ("ipynb", "docx", "pdf"):
        return suffix
    if suffix in PLAIN or name.lower() in NAMED:
        return "text"
    return None


def result(status, text="", note=""):
    return {"status": status, "text": text, "note": note}


def read(name, data, seconds=SECONDS):
    """{"status": "ok" | "unreadable" | "failed", "text", "note"}. Never raises for the
    content of the file."""
    if not kind(name):
        return result("unreadable", note=UNREADABLE)
    if not SLOTS.acquire(timeout=WAIT):
        return result("busy", note="Many files are being read. Ask again shortly.")
    try:
        done = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve()), name],
            input=data,
            check=False,
            capture_output=True,
            timeout=seconds,
            # A file made to break the reader finds no password of the server there.
            env={k: v for k, v in os.environ.items() if k in KEPT},
        )
    except subprocess.TimeoutExpired:
        return result("failed", note=f"Reading took more than {seconds} seconds.")
    finally:
        SLOTS.release()
    try:
        return json.loads(done.stdout)
    except ValueError:
        return result("failed", note="Reading this file needed more than is allowed.")


class Text:
    """Text that stops growing at the limit."""

    def __init__(self):
        self.parts, self.size, self.cut = [], 0, False

    def add(self, value):
        room = CHARS - self.size
        if len(value) > room:
            value, self.cut = value[: max(room, 0)], True
        self.parts.append(value)
        self.size += len(value)
        return not self.cut

    def value(self):
        # A database keeps no zero byte and no half of a character in text.
        text = "".join(self.parts).replace("\x00", "")
        return text.encode("utf-8", "replace").decode()


def plain(data, out):
    for encoding in ("utf-8-sig", "utf-16"):
        if encoding == "utf-16" and data[:2] not in (b"\xff\xfe", b"\xfe\xff"):
            continue
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            pass
    else:
        raise Unreadable("This is not a text file.")
    if "\x00" in text:
        raise Unreadable("This is not a text file.")
    lines = text.splitlines(keepends=True)
    if len(lines) <= BLOCK:
        out.add(text)
        return
    for start in range(0, len(lines), BLOCK):
        end = min(start + BLOCK, len(lines))
        if not out.add(f"[lines {start + 1}-{end}]\n" + "".join(lines[start:end])):
            return


def notebook(data, out):
    def joined(value):
        return "".join(value) if isinstance(value, list) else str(value or "")

    book = json.loads(data.decode("utf-8-sig"))
    for number, cell in enumerate(book["cells"], 1):
        found = [f"[cell {number}, {cell.get('cell_type', 'unknown')}]"]
        found.append(joined(cell.get("source")))
        for output in cell.get("outputs") or []:
            text = joined(
                output.get("text") or output.get("data", {}).get("text/plain")
            )
            if output.get("output_type") == "error":
                text = f"{output.get('ename')}: {output.get('evalue')}"
            if text:
                found.append("output:\n" + text)
        if not out.add("\n".join(found) + "\n\n"):
            return


def word(data, out):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        part = archive.open("word/document.xml")
        with part:
            xml = part.read(PART + 1)
    if len(xml) > PART:
        raise Unreadable("The document unpacks to more than is allowed.")
    parser = expat.ParserCreate(namespace_separator=" ")
    namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main "
    line, style, inside, count = [], [""], [False], [0]

    def refuse(*_):
        raise Unreadable("The document defines XML entities, which are not read.")

    def start(tag, attributes):
        tag = tag.removeprefix(namespace)
        if tag == "t":
            inside[0] = True
        elif tag == "tab":
            line.append("\t")
        elif tag == "br":
            line.append("\n")
        elif tag == "pStyle":
            style[0] = attributes.get(namespace + "val", "")

    def end(tag):
        tag = tag.removeprefix(namespace)
        if tag == "t":
            inside[0] = False
        elif tag == "p":
            text = "".join(line).strip()
            line.clear()
            name, style[0] = style[0], ""
            if not text:
                return
            if count[0] % 20 == 0:
                out.add(f"[paragraph {count[0] + 1}]\n")
            count[0] += 1
            if name.startswith(("Heading", "Title")):
                text = "## " + text
            if not out.add(text + "\n"):
                raise StopIteration

    parser.StartDoctypeDeclHandler = refuse
    parser.EntityDeclHandler = refuse
    parser.StartElementHandler = start
    parser.EndElementHandler = end

    def characters(text):
        if inside[0]:
            line.append(text)

    parser.CharacterDataHandler = characters
    try:
        parser.Parse(xml, True)
    except StopIteration:
        pass


def pdf(data, out):
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise Unreadable("The PDF is locked with a password.")
    empty = []
    for number, page in enumerate(reader.pages, 1):
        text = page.extract_text().strip()
        if not text:
            empty.append(number)
        if not out.add(f"[page {number}]\n{text}\n\n"):
            return ""
    if empty:
        many = "" if len(empty) == 1 else "s"
        return (
            f"No text on page{many} {', '.join(map(str, empty[:20]))}"
            f"{' and more' if len(empty) > 20 else ''}. It may be scanned or a picture."
        )
    return ""


def extract(name, data):
    out = Text()
    try:
        reader = {"text": plain, "ipynb": notebook, "docx": word, "pdf": pdf}
        note = reader[kind(name)](data, out) or ""
    except Unreadable as problem:
        return result("unreadable", note=str(problem))
    except MemoryError:
        return result("failed", note="Reading this file needed more than is allowed.")
    except Exception:  # noqa: BLE001 - a stranger made the file
        return result("failed", note="The file could not be read. It may be damaged.")
    if out.cut:
        note = f"Shortened to {CHARS:,} characters. {note}".strip()
    return result("ok", out.value(), note)


def main():
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    except (ImportError, ValueError, OSError):
        pass  # Windows and macOS: the time and output limits still hold.
    sys.stdout.write(json.dumps(extract(sys.argv[1], sys.stdin.buffer.read())))


if __name__ == "__main__":
    main()
