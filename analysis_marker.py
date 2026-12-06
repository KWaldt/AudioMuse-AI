"""Remembers which album was the newest when an analysis was last started.

Naive on purpose: the marker is written when the user starts an analysis from
the web UI, whether or not that run later finishes. The analysis page reads it
back to show "N albums added since" and to prefill the number of recent albums,
so a run only looks at albums added after the previous start.

The count is the marker album's position in the media server's "newest" list,
so no dates are compared. Only the newest LOOKAHEAD albums are searched.
"""
import logging

from database import get_db

logger = logging.getLogger(__name__)

LOOKAHEAD = 500

_TABLE_DDL = (
    "CREATE TABLE IF NOT EXISTS analysis_marker ("
    "id INTEGER PRIMARY KEY CHECK (id = 1), "
    "started_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, "
    "album_id TEXT NOT NULL, "
    "album_name TEXT, "
    "album_artist TEXT, "
    "num_recent_albums INTEGER)"
)


def _ensure_table(cur):
    cur.execute(_TABLE_DDL)


def _newest_albums(limit):
    from tasks.analysis.helper import _bind_server_context
    from tasks.mediaserver import context as server_context
    from tasks.mediaserver import get_recent_albums

    with server_context.use_server(_bind_server_context(None)):
        return get_recent_albums(limit) or []


def _album_id(album):
    return str(album.get('Id') or album.get('id') or '')


def _album_artist(album):
    return album.get('artist') or album.get('AlbumArtist') or album.get('albumArtist') or ''


def record_start(num_recent_albums):
    """Save the current newest album. Never raises: a failure here must not
    stop the analysis that was just queued."""
    try:
        newest = _newest_albums(1)
        if not newest or not _album_id(newest[0]):
            logger.warning("Analysis marker not saved: the media server listed no albums.")
            return
        album = newest[0]
        conn = get_db()
        with conn.cursor() as cur:
            _ensure_table(cur)
            cur.execute(
                "INSERT INTO analysis_marker "
                "(id, started_at, album_id, album_name, album_artist, num_recent_albums) "
                "VALUES (1, CURRENT_TIMESTAMP, %s, %s, %s, %s) "
                "ON CONFLICT (id) DO UPDATE SET started_at = EXCLUDED.started_at, "
                "album_id = EXCLUDED.album_id, album_name = EXCLUDED.album_name, "
                "album_artist = EXCLUDED.album_artist, "
                "num_recent_albums = EXCLUDED.num_recent_albums",
                (_album_id(album), album.get('Name') or album.get('name'),
                 _album_artist(album), num_recent_albums),
            )
        conn.commit()
        logger.info("Analysis marker saved: newest album is '%s'.", album.get('Name'))
    except Exception:
        logger.exception("Could not save the analysis marker")
        try:
            get_db().rollback()
        except Exception:
            pass


def read_marker():
    conn = get_db()
    with conn.cursor() as cur:
        _ensure_table(cur)
        cur.execute(
            "SELECT started_at, album_id, album_name, album_artist, num_recent_albums "
            "FROM analysis_marker WHERE id = 1"
        )
        row = cur.fetchone()
    conn.commit()
    if not row:
        return None
    started_at, album_id, album_name, album_artist, num = row
    return {
        'started_at': started_at.isoformat() + 'Z' if started_at else None,
        'album_id': album_id,
        'album_name': album_name,
        'album_artist': album_artist,
        'num_recent_albums': num,
    }


def since_last_start():
    """{'marker': ..., 'albums_since': int or None}. albums_since is None when
    the marker album is not among the newest LOOKAHEAD albums (deleted, re-tagged
    or simply too far back)."""
    marker = read_marker()
    if not marker:
        return {'marker': None, 'albums_since': None}
    albums_since = None
    for index, album in enumerate(_newest_albums(LOOKAHEAD)):
        if _album_id(album) == marker['album_id']:
            albums_since = index
            break
    return {'marker': marker, 'albums_since': albums_since, 'lookahead': LOOKAHEAD}
