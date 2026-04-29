# DJI MP4 Recovery

Scripts for recovering DJI drone videos that are missing their `moov` atom — the most
common corruption type, caused by the drone powering off before it finishes writing the file.

## Files

| File | Purpose |
|---|---|
| `recover_dji.py` | Extracts and remuxes H.264 video from a corrupt DJI MP4 |

> **Note:** `recover_dji.py` is currently at `/tmp/recover_dji.py`. Move it somewhere permanent before you need it again.

---

## Is this the right tool?

Run `ffprobe` on the corrupt file:

```bash
ffprobe corrupt.mp4
```

If the output contains **`moov atom not found`**, this tool will likely recover it.

If it says anything else (decoding errors, invalid data, etc.), the corruption is a
different type and this script won't help.

### What causes this corruption

DJI cameras write all video data to the file continuously during recording, then write
the `moov` atom (the index that makes it a valid MP4) at the very end. If the drone loses
power, crashes, or the battery dies before that final write completes, the video data is
intact but unreadable — there's no index pointing into it.

### What this tool does NOT fix

- **Corrupted SD card sectors** — partial data loss mid-file; frames will be garbled or missing even if recovery succeeds
- **Severely truncated files** — if recording stopped in the first few seconds, there may not be enough data to recover
- **Other brands** — the script is DJI-specific and relies on DJI's internal metadata track structure

---

## Requirements

- Python 3
- `ffmpeg` / `ffprobe`
- A **healthy `.mp4`** from the **same camera model** recorded at the same settings
  (resolution, framerate). This is used to extract the codec parameters (`avcC`/SPS/PPS)
  that tell decoders how to interpret the raw video data.

---

## Usage

Edit the constants at the top of `recover_dji.py`:

```python
CORRUPT    = '/path/to/corrupt.mp4'
HEALTHY    = '/path/to/healthy.mp4'   # same camera model, same settings
OUTPUT_MP4 = '/path/to/output.mp4'
FIRST_IDR  = 12953                    # see below if this needs changing
TIMESCALE  = 60000                    # from healthy.mp4 (see below)
FRAME_DUR  = 1001                     # from healthy.mp4 (see below)
```

Then run:

```bash
python3 recover_dji.py
```

---

## Finding `FIRST_IDR` for a different camera

`FIRST_IDR` is the file offset of the first IDR (keyframe) in the corrupt file's `mdat`.
For the DJI O4P it is `12953`, but it will differ for other models because the size of the
initialization metadata block varies.

Find it with:

```bash
python3 - << 'EOF'
import struct
with open('corrupt.mp4', 'rb') as f:
    f.seek(512)                           # skip ftyp/free atoms
    data = f.read(50000)
for i in range(len(data) - 5):
    s = struct.unpack('>I', data[i:i+4])[0]
    b = data[i+4]
    if 50000 < s < 6_000_000 and (b & 0x1f) == 5 and not (b >> 7):
        print(f'First IDR at file offset {512 + i}, size={s}')
        break
EOF
```

---

## Finding `TIMESCALE` and `FRAME_DUR` for a different framerate

Run `ffprobe` on the healthy file and look at the video stream:

```bash
ffprobe -v quiet -show_streams -select_streams v:0 healthy.mp4 | grep -E "r_frame_rate|time_base"
```

Example output for 59.94fps:
```
r_frame_rate=60000/1001
time_base=1/60000
```

Set `TIMESCALE=60000` and `FRAME_DUR=1001`.

For 30fps: `TIMESCALE=30000`, `FRAME_DUR=1001`.
For 24fps: `TIMESCALE=24000`, `FRAME_DUR=1001`.

---

## Compatibility

| Scenario | Works? |
|---|---|
| Same camera model (DJI O4P) | ✅ |
| Different DJI camera (Mini, Air, Mavic…) | ⚠️ Likely — needs a healthy clip from the **same model**, and `FIRST_IDR` may need updating |
| H.265 / HEVC video | ❌ No — script assumes H.264 NAL types |
| Different firmware with different interleave order | ❌ Script will stop early and report exactly where |
| File truncated mid-recording | ⚠️ Recovers whatever complete frames exist |

### How to tell if it worked for a different camera

The script prints progress as it goes. If it stops early (well under 90% of the file),
the likely causes are:

1. **Wrong `FIRST_IDR`** — the scan started at the wrong place. Use the finder script above.
2. **Different metadata tag bytes** — the script expects `0x1a` (djmd) then `0x12` (dbgi)
   after each video frame. DJI cameras from different product lines may use different
   protobuf fields. The error message will show you the unexpected byte, e.g.:
   ```
   Expected djmd (0x1a) at 298522, got 0x0a — stopping
   ```
   In that case, update the `peek[0] == 0x1a` and `peek2[0] == 0x12` checks in the script
   to match whatever bytes your camera actually writes.

---

## What is recovered (and what is lost)

- ✅ Full H.264 video at original resolution and framerate
- ✅ Correct timestamps (uniform framerate assumed)
- ❌ Audio (DJI O4P has no audio track; other models with audio will lose it)
- ❌ DJI telemetry / flight log metadata (djmd/dbgi tracks)
- ❌ GPS coordinates embedded in the video metadata
