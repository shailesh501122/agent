from pathlib import Path

import config


def _description(video_path, script):
    """Description + required music credit (NCS license) if music was used."""
    desc = script.get("description", "")
    credit_file = Path(video_path).parent / "music_credit.txt"
    if credit_file.exists():
        credit = credit_file.read_text(encoding="utf-8").strip()
        if credit:
            desc += (f"\n\nMusic: {credit}\n"
                     "Music provided by NoCopyrightSounds\n"
                     "Free Download/Stream: http://ncs.io")
    return desc


def upload_to_youtube(video_path, script, privacy=None):
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
    except ImportError:
        print("[upload] Google API libraries not installed; skipping upload.")
        print("[upload] pip install google-api-python-client google-auth-oauthlib")
        return None

    scopes = ["https://www.googleapis.com/auth/youtube.upload"]
    creds = None
    if config.YOUTUBE_TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(
            str(config.YOUTUBE_TOKEN_FILE), scopes
        )
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not config.YOUTUBE_CLIENT_SECRETS.exists():
                print("[upload] client_secrets.json missing; skipping upload.")
                return None
            flow = InstalledAppFlow.from_client_secrets_file(
                str(config.YOUTUBE_CLIENT_SECRETS), scopes
            )
            creds = flow.run_local_server(port=0)
        config.YOUTUBE_TOKEN_FILE.write_text(creds.to_json())

    youtube = build("youtube", "v3", credentials=creds)
    body = {
        "snippet": {
            "title": script["title"][:100],
            "description": _description(video_path, script),
            "tags": script.get("tags", []),
            "categoryId": config.YOUTUBE_CATEGORY_ID,
        },
        "status": {"privacyStatus": privacy or config.YOUTUBE_PRIVACY},
    }
    media = MediaFileUpload(str(video_path), mimetype="video/mp4", resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"[upload] {int(status.progress() * 100)}%")

    video_id = response.get("id")
    print(f"[upload] done: https://youtube.com/shorts/{video_id}")
    return video_id
