from concurrent.futures import ThreadPoolExecutor

import pytest

from git_fixture import FILES, build, overlaps


def test_three_disposable_branches():
    paths = ["notice/format.py", "notice/render.py", "notice/format.py"]

    def stage(i):
        p = paths[i]
        return build(FILES, p, FILES[p] + f"# worker {i}\n", str(i))

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(stage, range(3)))
    assert len({r["base"] for r in results}) == 1
    assert len({r["branch"] for r in results}) == 3
    for i, r in enumerate(results):
        assert f"+# worker {i}" in r["diff"]
        assert not any(d["missing"] for d in r["dependencies"])
    assert overlaps("notice/", paths[0]) and not overlaps(paths[0], paths[1])
    assert build(FILES, paths[0], "# missing\n", "test")["dependencies"][0]["missing"]
    for path in ["../secret", "/tmp/x", ".git/config", "notice/../notice/format.py"]:
        with pytest.raises(ValueError):
            build(FILES, path, "x", "test")
