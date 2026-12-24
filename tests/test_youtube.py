from gnome_adb_tv_remote.core.adb_client import MediaInfo
from gnome_adb_tv_remote.core.youtube import VideoDetails, find_url, is_youtube, parse_video_ids

A, B, C = "aaaaaaaaaaa", "bbbbbbb-_bb", "ccccccccccc"
VIDEOS = {
    A: VideoDetails("First Video", "Some Channel", "https://www.youtube.com/@some"),
    B: VideoDetails("A Song", "Some Artist - Topic", "https://www.youtube.com/channel/UC1"),
}


def fetch(video_id):
    if video_id not in VIDEOS:
        raise OSError("401")
    return VIDEOS[video_id]


def test_video_ids_from_the_log():
    line = "12-24 21:53:13.522 1 1 I cobalt  : [INFO:cobalt/shell/browser/shell.cc:688] Navigated to https://www.youtube.com/tv#/"
    log = "\r\n".join([
        f"{line}watch?v={A}&list=RDabc", f"{line}search?", f"{line}watch?v={B}", f"{line}watch?list=x&v={A}",
        f'I cobalt: "Refused", source: https://www.youtube.com/tv#/watch?v={C} (0)',
    ])
    assert parse_video_ids(log) == [A, B]
    assert parse_video_ids("") == []


def test_video_and_channel_of_the_matching_title():
    assert find_url("first  video", "Some Channel", [C, B, A], fetch=fetch) == f"https://www.youtube.com/watch?v={A}"
    assert find_url("First Video", "Some Channel", [B, A], channel=True, fetch=fetch) == "https://www.youtube.com/@some"


def test_translated_title_is_found_by_the_channel():
    assert find_url("Bir Şarkı", "Some Artist", [A, B], fetch=fetch) == f"https://www.youtube.com/watch?v={B}"


def test_another_video_is_not_opened():
    url = find_url("Other & More", "Someone", [C, A], fetch=fetch)
    assert url == "https://www.youtube.com/results?search_query=Other+%26+More+Someone"
    url = find_url("Other", "Someone", [], channel=True, fetch=fetch)
    assert url == "https://www.youtube.com/results?search_query=Someone&sp=EgIQAg%3D%3D"


def test_is_youtube():
    def info(package, title="Title"):
        return MediaInfo(title, None, None, package, "Playing", 0, 0)

    assert is_youtube(info("com.google.android.youtube.tv"))
    assert not is_youtube(info("com.google.android.youtube.tv", title=None))
    assert not is_youtube(info("com.spotify.tv.android"))
    assert not is_youtube(None)
