
import os
import re
import uuid
import subprocess
import imageio_ffmpeg

from pathlib import Path
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="CLIPPER PRO API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

BASE = Path(__file__).parent
UPLOAD_DIR = BASE / "uploads"
OUTPUT_DIR = BASE / "outputs"

UPLOAD_DIR.mkdir(exist_ok=True)
OUTPUT_DIR.mkdir(exist_ok=True)

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

app.mount("/outputs", StaticFiles(directory=str(OUTPUT_DIR)), name="outputs")


def run_command(command):
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=600
    )


def get_duration(path):
    result = run_command([
        FFMPEG, "-hide_banner", "-i", str(path), "-f", "null", "-"
    ])

    match = re.search(
        r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)",
        result.stderr
    )

    if not match:
        raise ValueError("Video duration could not be detected.")

    hours, minutes, seconds = match.groups()

    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def detect_moments(path):
    result = run_command([
        FFMPEG,
        "-hide_banner",
        "-i", str(path),
        "-vf", "select='gt(scene,0.25)',showinfo",
        "-an",
        "-f", "null",
        "-"
    ])

    moments = re.findall(
        r"pts_time:([0-9.]+)",
        result.stderr
    )

    return [float(t) for t in moments]


@app.get("/")
def home():
    return {
        "app": "CLIPPER PRO",
        "status": "online",
        "message": "Video processing API is ready"
    }


@app.post("/api/clips")
async def create_clips(
    file: UploadFile = File(...),
    duration: int = Form(30),
    count: int = Form(3)
):
    if duration not in [30, 60, 90]:
        raise HTTPException(400, "Duration must be 30, 60 or 90.")

    if count not in [3, 5, 10]:
        raise HTTPException(400, "Clip count must be 3, 5 or 10.")

    if not file.filename.lower().endswith(
        (".mp4", ".mov", ".webm", ".mkv")
    ):
        raise HTTPException(400, "Unsupported video format.")

    job_id = uuid.uuid4().hex
    input_path = UPLOAD_DIR / f"{job_id}.mp4"

    try:
        with input_path.open("wb") as buffer:
            while chunk := await file.read(1024 * 1024):
                buffer.write(chunk)

        total = get_duration(input_path)

        if total < duration:
            raise HTTPException(
                400,
                f"Video must be at least {duration} seconds long."
            )

        moments = detect_moments(input_path)

        # Select different detected moments across the video.
        if moments:
            selected = []
            for i in range(count):
                index = round(
                    i * (len(moments) - 1) / max(1, count - 1)
                )
                selected.append(moments[index])
        else:
            selected = [
                total * (i + 1) / (count + 1)
                for i in range(count)
            ]

        clips = []

        for i, moment in enumerate(selected):
            start = max(
                0,
                min(moment - duration * 0.25, total - duration)
            )

            output_path = OUTPUT_DIR / f"{job_id}_{i+1}.mp4"

            result = run_command([
                FFMPEG,
                "-y",
                "-ss", str(start),
                "-i", str(input_path),
                "-t", str(duration),
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-crf", "23",
                "-c:a", "aac",
                "-movflags", "+faststart",
                str(output_path)
            ])

            if result.returncode != 0:
                raise RuntimeError("Clip rendering failed.")

            clips.append({
                "name": f"Clip {i+1}",
                "start": round(start, 2),
                "duration": duration,
                "url": f"/outputs/{output_path.name}"
            })

        return {
            "success": True,
            "message": "Clips created successfully.",
            "method": "Automatic scene-change detection",
            "clips": clips
        }

    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(500, str(error))
    finally:
        if input_path.exists():
            input_path.unlink()
        await file.close()
      
