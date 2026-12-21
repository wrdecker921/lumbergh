"""The file list says every way the session's folder is spelled, for paths printed either way."""

from pathlib import Path

from lumbergh.routers import sessions


def test_a_symlinked_folder_is_given_both_ways(tmp_path):
    real = tmp_path / "var" / "home" / "me" / "proj"
    real.mkdir(parents=True)
    (tmp_path / "home").symlink_to(tmp_path / "var" / "home")
    linked = tmp_path / "home" / "me" / "proj"
    answer = sessions._files_answer([], str(linked))
    assert answer["root"] == str(linked)
    assert answer["roots"] == [str(linked), str(real)]
    assert answer["homes"][0] == str(Path.home())


def test_a_plain_folder_is_given_once(tmp_path):
    assert sessions._files_answer([], str(tmp_path))["roots"] == [str(tmp_path.resolve())]
