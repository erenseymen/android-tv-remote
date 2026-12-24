"""
Finds the web addresses of the YouTube video playing on the TV.

The media session only has the title and the channel's name. The YouTube app logs
the address of each video it opens, though, and YouTube's oEmbed service tells
the title and channel of a video, to check that it is the one playing.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.request
from typing import Callable, NamedTuple
from urllib.parse import urlencode

from .adb_client import AdbTcpClient, MediaInfo

logger = logging.getLogger(__name__)

_PACKAGE_PREFIX = "com.google.android.youtube."  # also YouTube Kids and Music
_CHANNELS_ONLY = "EgIQAg=="  # the search filter "Type: Channel"
_MAX_IDS = 5


class VideoDetails(NamedTuple):
    title: str
    channel: str
    channel_url: str


def is_youtube(info: MediaInfo | None) -> bool:
    return bool(info and info.title and (info.package_name or "").startswith(_PACKAGE_PREFIX))


def parse_video_ids(log: str) -> list[str]:
    """The videos in the YouTube app's log lines, the latest first."""
    ids = re.findall(r"Navigated to https://www\.youtube\.com/tv\S*[?&]v=([\w-]{11})(?![\w-])", log)
    return list(dict.fromkeys(reversed(ids)))[:_MAX_IDS]


def recent_video_ids(adb: AdbTcpClient) -> list[str]:
    """The videos that the TV opened lately, the latest first. Blocking.

    Empty if the app doesn't log them, or the log was overwritten since.
    """
    return parse_video_ids(adb.shell("logcat -d | grep 'Navigated to https://www.youtube.com/tv' | tail -n 20").stdout)


def _fetch_details(video_id: str) -> VideoDetails:
    query = urlencode({"format": "json", "url": video_url(video_id)})
    with urllib.request.urlopen(f"https://www.youtube.com/oembed?{query}", timeout=5) as response:
        data = json.load(response)
    return VideoDetails(data["title"], data["author_name"], data["author_url"])


def video_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def _search_url(text: str, **filters: str) -> str:
    return "https://www.youtube.com/results?" + urlencode({"search_query": text, **filters})


def _comparable(text: str) -> str:
    return " ".join(text.split()).casefold()


def _channel_name(video: VideoDetails) -> str:
    return video.channel.removesuffix(" - Topic")  # YouTube's own channels for artists


def find_url(
    playing: MediaInfo,
    video_ids: list[str],
    *,
    channel: bool = False,
    fetch: Callable[[str], VideoDetails] = _fetch_details,
) -> str:
    """The address of the playing video, or of its channel; otherwise of a search for it. Blocking.

    Args:
        playing: What the TV reports. It joins the title, the channel (or artist) and the
            album with commas, so with commas in the names they may be split wrongly here.
        video_ids: Videos that it may be, the likeliest first.
        channel: Whether to find the channel instead of the video.
        fetch: Gets the details of a video.
    """
    title, artist = playing.title or "", playing.artist
    # Compared as a whole, so it doesn't matter where it was split
    text = _comparable(", ".join(filter(None, (title, artist, playing.album)))) + ","
    details: dict[str, VideoDetails] = {}
    for video_id in video_ids:
        try:
            video = details[video_id] = fetch(video_id)
        except (OSError, ValueError, KeyError) as e:
            # E.g. videos that may not be embedded have no details
            logger.debug(f"No details of the video {video_id}: {e}")
            continue
        if text.startswith(_comparable(f"{video.title}, {_channel_name(video)}") + ","):
            return video.channel_url if channel else video_url(video_id)
    # A song may have another artist than its channel, and the TV may show a translated title
    for matches in (
        lambda video: _comparable(video.title) == _comparable(title),
        lambda video: f", {_comparable(_channel_name(video))}," in text,
    ):
        for video_id, video in details.items():
            if matches(video):
                return video.channel_url if channel else video_url(video_id)
    if channel and artist:
        return _search_url(artist, sp=_CHANNELS_ONLY)
    return _search_url(f"{title} {artist or ''}".strip())
