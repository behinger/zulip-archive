"""
This library helps populate a series of JSON files from a
running Zulip instance.

Conceptually it just moves data in one direction:

    Zulip -> file system (JSON files)

This is probably the most technical part of the archive codebase
for now.  Conceptually, it's just connecting to Zulip with the
Python API for Zulip and getting recent messages.

Some of the details are about getting incremental updates from
Zulip.  See `populate_incremental`, but the gist of it is that
we read `latest_id` from the JSON and then use that as the
`anchor` in the API request to Zulip.

About the data:

    The json format for stream_index.json is something like below:

    {
        'time': <the last time stream_index.md was updated>,
        'streams': {
            stream_name: {
                'id': stream_id,
                'latest_id': id of latest post in stream,
                'topic_data': {
                    topic_name: {
                        topic_size: num posts in topic,
                        latest_date: time of latest post }}}}}

    stream_index.json is created in the top level of the JSON directory.

    This directory also contains a subdirectory for each archived stream.

    In each stream subdirectory, there is a json file for each topic in that stream.

    This json file is a list of message objects,
    as desribed at https://zulip.com/api/get-messages
"""

import json
import time
from datetime import datetime
from pathlib import Path
import re
import requests
import configparser
import os
from .common import (
    exit_immediately,
    open_outfile,
)
from .url import (
    sanitize_stream,
    sanitize,
)


def dump_json(js, outfile):
    json.dump(js, outfile, ensure_ascii=False, sort_keys=True, indent=4)


# Takes a list of messages. Returns a dict mapping topic names to lists of messages in that topic.
def separate_results(list):
    map = {}
    for m in list:
        if m["subject"] not in map:
            map[m["subject"]] = [m]
        else:
            map[m["subject"]].append(m)
    return map


# Retrieves all messages matching request from Zulip, starting at post id anchor.
# As recommended in the Zulip API docs, requests 1000 messages at a time.
# Returns a list of messages.
def request_all(client, request, anchor=0):
    request["anchor"] = anchor
    request["num_before"] = 0
    request["num_after"] = 1000
    response = safe_request(client.get_messages, request)
    msgs = response["messages"]
    while not response["found_newest"]:
        request["anchor"] = response["messages"][-1]["id"] + 1
        response = safe_request(client.get_messages, request)
        msgs = msgs + response["messages"]
    return msgs


# runs client.cmd(args). If the response is a rate limit error, waits
# the requested time and then retries the request.
def safe_request(cmd, *args, **kwargs):
    rsp = cmd(*args, **kwargs)
    while rsp["result"] == "error":
        if "retry-after" in rsp:
            print("timeout hit: {}".format(rsp["retry-after"]))
            time.sleep(float(rsp["retry-after"]) + 1)
            rsp = cmd(*args, **kwargs)
        else:
            exit_immediately(rsp["msg"])
    return rsp


def get_streams(client):
    # Fetch metadata on all streams the current user has access to.
    # We will filter these for processing via is_valid_stream_name.
    response = safe_request(
        client.get_streams,
        include_public=True,
        include_subscribed=True,
        include_web_public=True,
    )
    return response["streams"]


# Retrieves all messages from Zulip and builds a cache at json_root.
def populate_all(
    client,
    json_root,
    is_valid_stream_name,
):
    all_streams = get_streams(client)
    streams = [s for s in all_streams if is_valid_stream_name(s)]

    streams_data = {}

    for s in streams:
        stream_name = s["name"]
        stream_id = s["stream_id"]

        print(stream_name)

        topics = safe_request(client.get_stream_topics, stream_id)["topics"]

        latest_id = 0  # till we know better

        topic_data = {}

        for t in topics:
            topic_name = t["name"]

            request = {
                "narrow": [
                    {"operator": "stream", "operand": stream_name},
                    {"operator": "topic", "operand": topic_name},
                ],
                "client_gravatar": True,
                "apply_markdown": True,
            }

            messages = request_all(client, request)

            topic_count = len(messages)
            last_message = messages[-1]
            latest_date = last_message["timestamp"]

            topic_data[topic_name] = dict(size=topic_count, latest_date=latest_date)

            latest_id = max(latest_id, last_message["id"])

            dump_topic_messages(json_root, s, topic_name, messages, client=client)

        stream_data = dict(
            id=stream_id,
            latest_id=latest_id,
            topic_data=topic_data,
        )

        streams_data[stream_name] = stream_data

    js = dict(streams=streams_data, time=time.time())
    dump_stream_index(json_root, js)


# Retrieves only new messages from Zulip, based on timestamps from the last update.
# Raises an exception if there is no index at json_root/stream_index.json
def populate_incremental(
    client,
    json_root,
    is_valid_stream_name,
):
    streams = get_streams(client)
    stream_index = json_root / Path("stream_index.json")

    if not stream_index.exists():
        error_msg = """
    You are trying to incrementally update your index, but we cannot find
    a stream index at {}.

    Most likely, you have never built the index.  You can use the -t option
    of this script to build a full index one time.

    (It's also possible that you have built the index but modified the configuration
    or moved files in your file system.)
            """.format(
            stream_index
        )
        exit_immediately(error_msg)

    f = stream_index.open("r", encoding="utf-8")
    js = json.load(f)
    f.close()

    for s in (s for s in streams if is_valid_stream_name(s)):
        print(s["name"])
        if s["name"] not in js["streams"]:
            js["streams"][s["name"]] = {
                "id": s["stream_id"],
                "latest_id": 0,
                "topic_data": {},
            }
        request = {
            "narrow": [{"operator": "stream", "operand": s["name"]}],
            "client_gravatar": True,
            "apply_markdown": True,
        }
        new_msgs = request_all(
            client, request, js["streams"][s["name"]]["latest_id"] + 1
        )
        if len(new_msgs) > 0:
            js["streams"][s["name"]]["latest_id"] = new_msgs[-1]["id"]
        nm = separate_results(new_msgs)
        for topic_name in nm:
            p = (
                json_root
                / Path(sanitize_stream(s["name"], s["stream_id"]))
                / Path(sanitize(topic_name) + ".json")
            )
            topic_exists = p.exists()
            old = []
            if topic_exists:
                f = p.open("r", encoding="utf-8")
                old = json.load(f)
                f.close()
            m = nm[topic_name]
            new_topic_data = {
                "size": len(m) + len(old),
                "latest_date": m[-1]["timestamp"],
            }
            js["streams"][s["name"]]["topic_data"][topic_name] = new_topic_data
            dump_topic_messages(json_root, s, topic_name, old + m, client=client)

    js["time"] = time.time()
    dump_stream_index(json_root, js)


def dump_stream_index(json_root, js):
    if not ("streams" in js and "time" in js):
        raise Exception("programming error")

    out = open_outfile(json_root, Path("stream_index.json"), "w")
    dump_json(js, out)
    out.close()


def dump_topic_messages(json_root, stream_data, topic_name, message_data, client=None, zulip_url=None):
    stream_name = stream_data["name"]
    stream_id = stream_data["stream_id"]
    sanitized_stream_name = sanitize_stream(stream_name, stream_id)
    stream_dir = json_root / Path(sanitized_stream_name)

    sanitized_topic_name = sanitize(topic_name)
    topic_fn = sanitized_topic_name + ".json"

    out = open_outfile(stream_dir, topic_fn, "w")
    msgs = [slim_message(m) for m in message_data]
    dump_json(msgs, out)
    out.close()
    # After dumping JSON, collect any user_uploads found and download them.
    all_uploads = []
    for m in msgs:
        ups = m.get("user_uploads", [])
        for u in ups:
            if u not in all_uploads:
                all_uploads.append(u)

    if client and all_uploads:
        dest = stream_dir / Path("user_uploads")
        try:
            download_user_uploads(client, zulip_url, all_uploads, dest)
        except Exception:
            # Do not fail the whole pipeline if downloads fail; log to stdout.
            print(f"warning: failed to download uploads for {stream_name} / {topic_name}")


def slim_message(msg):
    fields = [
        "content",
        "id",
        "sender_full_name",
        "timestamp",
    ]
    base = {k: v for k, v in msg.items() if k in fields}
    content = msg.get("content", "")
    uploads = find_user_upload_pngs(content)
    if uploads:
        base["user_uploads"] = uploads
    return base


def find_user_upload_pngs(content):
    """Return a list of user_upload PNG paths found in HTML `content`.

    Matches occurrences like `/user_uploads/4/28/.../image.png` in href/src attributes.
    """
    if not content:
        return []
    # look for /user_uploads/... .png in href or src attributes
    pattern = r'/user_uploads/[^" ]+?\.png'
    matches = re.findall(pattern, content, flags=re.IGNORECASE)
    # deduplicate while preserving order
    seen = set()
    out = []
    for m in matches:
        if m not in seen:
            seen.add(m)
            out.append(m)
    return out


def get_temporary_upload_url(client, zulip_url, upload_path):
    """Return a full temporary URL for an upload path using Zulip API.

    Tries to use the provided `client` via `client.get_user_uploads` through
    `safe_request`. Falls back to calling the API directly using basic auth
    from `./zuliprc`.
    """
    p = upload_path.lstrip("/")
    if p.startswith("user_uploads/"):
        p = p[len("user_uploads/"):]
    parts = p.split("/")
    if len(parts) < 2:
        return None
    realm_id = parts[0]
    filename = "/".join(parts[1:])

    # First try client.get_user_uploads if available
    if hasattr(client, "get_user_uploads"):
        try:
            rsp = safe_request(client.get_user_uploads, realm_id, filename)
            if rsp.get("result") == "success" and "url" in rsp:
                url = rsp["url"]
                if url.startswith("/"):
                    return zulip_url.rstrip("/") + url
                return url
        except Exception:
            pass

    # Fallback: call the API directly using zuliprc credentials
    cfg = configparser.RawConfigParser()
    cfg.read("./zuliprc")
    try:
        email = cfg.get("api", "email")
        api_key = cfg.get("api", "key")
    except Exception:
        return None

    # If zulip_url wasn't provided, try to read it from zuliprc 'site'
    if not zulip_url:
        try:
            zulip_url = cfg.get("api", "site")
        except Exception:
            return None

    api_url = zulip_url.rstrip("/") + f"/api/v1/user_uploads/{realm_id}/{filename}"
    r = requests.get(api_url, auth=(email, api_key))
    r.raise_for_status()
    j = r.json()
    if j.get("result") == "success" and "url" in j:
        url = j["url"]
        if url.startswith("/"):
            return zulip_url.rstrip("/") + url
        return url
    return None


def _download_to_path(url, outpath):
    r = requests.get(url, stream=True)
    r.raise_for_status()
    with open(outpath, "wb") as f:
        for chunk in r.iter_content(8192):
            if chunk:
                f.write(chunk)


def download_user_uploads(client, zulip_url, upload_paths, dest_dir):
    """Download the given upload paths (list of `/user_uploads/...png`) into `dest_dir`.

    Returns a list of tuples `(upload_path, saved_path_or_None, error_or_None)`.
    """
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    results = []
    for up in upload_paths:
        try:
            tmp_url = get_temporary_upload_url(client, zulip_url, up)
            if not tmp_url:
                results.append((up, None, "no_temporary_url"))
                continue
            # Preserve the full relative path under `user_uploads/` to avoid
            # collisions. For an upload path like
            # `/user_uploads/4/28/hash/image.png` we save into
            # `dest/4/28/hash/image.png`.
            up_clean = up.lstrip("/")
            if up_clean.startswith("user_uploads/"):
                rel_path = up_clean[len("user_uploads/"):]
            else:
                # If the path didn't include the prefix, just use the whole thing
                rel_path = up_clean

            outpath = dest / Path(rel_path)
            outpath.parent.mkdir(parents=True, exist_ok=True)
            _download_to_path(tmp_url, outpath)
            results.append((up, str(outpath), None))
        except Exception as e:
            results.append((up, None, str(e)))
    return results
