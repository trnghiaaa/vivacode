"""Unit tests for .vivaignore parsing, exclude matching, LFS, and binary detection."""

import codecs

from vivacode.analysis.excludes import (
    BINARY_SNIFF_BYTES,
    compile_exclude_patterns,
    is_binary_chunk,
    is_binary_content,
    is_excluded,
    is_lfs_pointer,
    parse_vivaignore,
)


def test_parse_vivaignore_strips_comments_blanks_slashes_and_duplicates() -> None:
    raw = """
    # Generated outputs
    /generated/
    ./build\\assets/
    *.min.js

    generated/
    # trailing comment line
      *.lock
    """
    assert parse_vivaignore(raw) == [
        "generated/",
        "build/assets/",
        "*.min.js",
        "*.lock",
    ]


def test_compile_and_match_exclude_patterns() -> None:
    patterns = compile_exclude_patterns(
        ["node_modules/", "dist/", "*.lock", "package-lock.json", "*.min.js"],
        ["docs/generated/", "vendor/"],
        ["fixtures/**/*.snap", "# ignore comment", ""],
    )

    assert is_excluded("node_modules/react/index.js", patterns) is True
    assert is_excluded("frontend/node_modules/react/index.js", patterns) is True
    assert is_excluded("dist/bundle.js", patterns) is True
    assert is_excluded("uv.lock", patterns) is True
    assert is_excluded("frontend/package-lock.json", patterns) is True
    assert is_excluded("assets/app.min.js", patterns) is True
    assert is_excluded("docs/generated/api.html", patterns) is True
    assert is_excluded("src/vendor/lib.py", patterns) is True
    assert is_excluded("fixtures/a/b/out.snap", patterns) is True

    assert is_excluded("src/app.js", patterns) is False
    assert is_excluded("docs/guide.md", patterns) is False
    assert is_excluded("my_node_modules/file.js", patterns) is False


def test_is_lfs_pointer_detects_lf_and_crlf_and_skips_regular_files() -> None:
    lf_pointer = (
        b"version https://git-lfs.github.com/spec/v1\n"
        b"oid sha256:4d7a214614ab2935c943f9e0ff69d22eadbb8f32b1258daaa5e2ca24d17e2393\n"
        b"size 12345\n"
    )
    crlf_pointer = lf_pointer.replace(b"\n", b"\r\n")

    assert is_lfs_pointer(lf_pointer) is True
    assert is_lfs_pointer(crlf_pointer) is True
    assert is_lfs_pointer(lf_pointer, file_size=2048) is False
    assert is_lfs_pointer(b"// comment\nversion https://git-lfs.github.com/spec/v1\n") is False
    assert is_lfs_pointer(b"version https://git-lfs.github.com/spec/v1\n") is False


def test_is_binary_chunk_handles_utf8_split_across_8kb_boundary_and_rejects_binary() -> None:
    # Place a 3-byte UTF-8 character ("ế") across the 8192-byte sniff boundary.
    prefix = b"a" * (BINARY_SNIFF_BYTES - 1)
    char_bytes = "ế".encode()
    full_bytes = prefix + char_bytes + b"\n"

    head = full_bytes[:BINARY_SNIFF_BYTES]
    tail = full_bytes[BINARY_SNIFF_BYTES:]
    decoder = codecs.getincrementaldecoder("utf-8")()

    assert is_binary_chunk(head, decoder=decoder, final=False) is False
    assert is_binary_chunk(tail, decoder=decoder, final=True) is False

    # Truncated multi-byte sequence at EOF is rejected once final=True.
    trunc_decoder = codecs.getincrementaldecoder("utf-8")()
    assert is_binary_chunk(head, decoder=trunc_decoder, final=False) is False
    assert is_binary_chunk(b"", decoder=trunc_decoder, final=True) is True

    assert is_binary_content(b"hello\x00world") is True
    assert is_binary_content(b"\xff\xfe\xfd") is True
    assert is_binary_content(b"public class Main {}\n") is False
