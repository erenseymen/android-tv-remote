from gnome_adb_tv_remote.core.adb_client import MediaInfo, _parse_description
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


def playing(description):
    title, artist, album = _parse_description(description)
    return MediaInfo(title, artist, album, "com.google.android.youtube.tv", "Playing", 0, 0)


def test_video_ids_from_the_log():
    line = "12-24 21:53:13.522 1 1 I cobalt  : [INFO:cobalt/shell/browser/shell.cc:688] Navigated to https://www.youtube.com/tv#/"
    log = "\r\n".join([
        f"{line}watch?v={A}&list=RDabc", f"{line}search?", f"{line}watch?v={B}", f"{line}watch?list=x&v={A}",
        f'I cobalt: "Refused", source: https://www.youtube.com/tv#/watch?v={C} (0)',
    ])
    assert parse_video_ids(log) == [A, B]
    assert parse_video_ids("") == []


def test_video_and_channel_of_the_matching_title():
    assert find_url(playing("first  video, Some Channel, null"), [C, B, A], fetch=fetch) == f"https://www.youtube.com/watch?v={A}"
    assert find_url(playing("First Video, Some Channel, null"), [B, A], channel=True, fetch=fetch) == "https://www.youtube.com/@some"


def test_translated_title_is_found_by_the_channel():
    assert find_url(playing("Bir Şarkı, Some Artist, An Album"), [A, B], fetch=fetch) == f"https://www.youtube.com/watch?v={B}"


def test_another_video_is_not_opened():
    url = find_url(playing("Other & More, Someone, null"), [C, A], fetch=fetch)
    assert url == "https://www.youtube.com/results?search_query=Other+%26+More+Someone"
    url = find_url(playing("Other, Someone, null"), [], channel=True, fetch=fetch)
    assert url == "https://www.youtube.com/results?search_query=Someone&sp=EgIQAg%3D%3D"


def test_is_youtube():
    def info(package, title="Title"):
        return MediaInfo(title, None, None, package, "Playing", 0, 0)

    assert is_youtube(info("com.google.android.youtube.tv"))
    assert not is_youtube(info("com.google.android.youtube.tv", title=None))
    assert not is_youtube(info("com.spotify.tv.android"))
    assert not is_youtube(None)


def test_commas_in_the_names():
    videos = {
        A: VideoDetails("Hello", "Another Channel", "https://www.youtube.com/@another"),
        B: VideoDetails("Hello, World", "Tyler, The Creator", "https://www.youtube.com/@tyler"),
    }
    for description in ("Hello, World, Tyler, The Creator, null", "Hello, World, Tyler, The Creator, One, Two"):
        for channel, url in ((False, f"https://www.youtube.com/watch?v={B}"), (True, "https://www.youtube.com/@tyler")):
            assert find_url(playing(description), [A, B], channel=channel, fetch=videos.get) == url
    # Also when the title is translated
    assert find_url(playing("Merhaba, Tyler, The Creator, null"), [A, B], fetch=videos.get).endswith(B)
