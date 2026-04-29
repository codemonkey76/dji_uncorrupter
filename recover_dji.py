#!/usr/bin/env python3
"""
DJI MP4 recovery script: extracts H.264 video from a corrupt DJI MP4
that is missing the moov atom. Uses the structure: djmd -> dbgi -> avc1.
Requires a healthy.mp4 from the same camera for the avcC parameters.
"""
import struct, os, subprocess, sys

CORRUPT = '/home/shane/Videos/test/corrupt.mp4'
HEALTHY = '/home/shane/Videos/test/healthy.mp4'
OUTPUT_H264 = '/tmp/recovered.h264'
OUTPUT_MP4  = '/home/shane/Videos/test/corrupt_fixed.mp4'

FIRST_IDR = 12953   # confirmed offset of first IDR frame in corrupt.mp4
TIMESCALE = 60000   # from healthy.mp4
FRAME_DUR = 1001    # pts step per frame (=1001/60000 ≈ 59.94fps)

def rb32(f):
    return struct.unpack('>I', f.read(4))[0]

def skip_pb_chunk(f):
    """
    Parse a protobuf length-delimited chunk at current file position.
    Returns total bytes consumed (tag + varint + payload), or None on error.
    """
    tag_byte = f.read(1)
    if not tag_byte: return None
    tag = tag_byte[0]
    if (tag & 7) != 2: return None  # must be length-delimited (wire type 2)
    # Decode varint length
    v = 0; shift = 0; vbytes = 0
    while True:
        b = f.read(1)
        if not b: return None
        bv = b[0]; vbytes += 1
        v |= (bv & 0x7f) << shift; shift += 7
        if not (bv & 0x80): break
    f.seek(v, 1)   # skip payload
    return 1 + vbytes + v

# ---- Extract avcC from healthy.mp4 ----
print("Extracting codec params from healthy.mp4 ...")
with open(HEALTHY, 'rb') as f:
    f.seek(0, 2); fsz = f.tell()
    f.seek(max(0, fsz - 15*1024*1024))
    tail = f.read()

idx = tail.find(b'avcC')
assert idx >= 0, "avcC not found in healthy.mp4"
p = idx + 4   # skip the 4-byte 'avcC' type string

ver     = tail[p]; p += 1
profile = tail[p]; p += 1
compat  = tail[p]; p += 1
level   = tail[p]; p += 1
nal_sz  = (tail[p] & 3) + 1; p += 1
num_sps = tail[p] & 0x1f;    p += 1
sps_len = struct.unpack('>H', tail[p:p+2])[0]; p += 2
sps_nal = tail[p:p+sps_len]; p += sps_len
num_pps = tail[p]; p += 1
pps_len = struct.unpack('>H', tail[p:p+2])[0]; p += 2
pps_nal = tail[p:p+pps_len]

assert sps_nal[0] == 0x67, f"SPS NALU header wrong: {sps_nal[0]:#x}"
print(f"  Profile={profile} Level={level} nal_sz={nal_sz}")
print(f"  SPS ({sps_len}b): {sps_nal[:8].hex()}...")
print(f"  PPS ({pps_len}b): {pps_nal.hex()}")

# ---- Scan and extract H.264 frames ----
print(f"\nExtracting H.264 frames from {CORRUPT} ...")
STARTCODE = b'\x00\x00\x00\x01'

frames_found = 0
idr_found = 0
errors = 0
last_report = 0

with open(CORRUPT, 'rb') as fin, open(OUTPUT_H264, 'wb') as fout:
    fin.seek(0, 2); file_size = fin.tell()

    # Write SPS + PPS as Annex B header
    fout.write(STARTCODE + sps_nal)
    fout.write(STARTCODE + pps_nal)

    cur = FIRST_IDR

    while cur + 8 < file_size:
        fin.seek(cur)

        # Read AVCC frame
        avcc_len = rb32(fin)
        nal_byte  = fin.read(1)[0]
        nal_type  = nal_byte & 0x1f
        forbidden = (nal_byte >> 7) & 1

        if forbidden or nal_type not in {1, 5}:
            print(f"  Stopped at {cur}: unexpected nal={nal_byte:#x} (forbidden={forbidden}, type={nal_type})")
            errors += 1
            break
        if avcc_len < 1000 or avcc_len > 10_000_000:
            print(f"  Stopped at {cur}: avcc_len={avcc_len} out of range")
            errors += 1
            break

        # Write this NAL unit as Annex B
        fin.seek(cur + 4)  # back to after the 4-byte length
        nal_data = fin.read(avcc_len)
        if len(nal_data) < avcc_len:
            print(f"  EOF while reading frame at {cur}")
            break

        fout.write(STARTCODE + nal_data)
        frames_found += 1
        if nal_type == 5:
            idr_found += 1

        frame_end = cur + 4 + avcc_len

        # Report progress
        pct = frame_end * 100 // file_size
        if pct >= last_report + 5:
            print(f"  {pct}% - {frames_found} frames ({idr_found} IDR)", flush=True)
            last_report = pct

        # Parse djmd chunk (protobuf field 3, wire type 2 → tag 0x1a)
        fin.seek(frame_end)
        peek = fin.read(1)
        if not peek: break
        fin.seek(-1, 1)

        if peek[0] == 0x1a:   # djmd
            djmd_total = skip_pb_chunk(fin)
            if djmd_total is None:
                print(f"  Failed to parse djmd at {frame_end}")
                errors += 1
                break
        else:
            print(f"  Expected djmd (0x1a) at {frame_end}, got {peek[0]:#x} - stopping")
            errors += 1
            break

        # Parse dbgi chunk (protobuf field 2, wire type 2 → tag 0x12)
        dbgi_start = frame_end + djmd_total
        fin.seek(dbgi_start)
        peek2 = fin.read(1)
        if not peek2: break
        fin.seek(-1, 1)

        if peek2[0] == 0x12:   # dbgi
            dbgi_total = skip_pb_chunk(fin)
            if dbgi_total is None:
                print(f"  Failed to parse dbgi at {dbgi_start}")
                errors += 1
                break
        else:
            print(f"  Expected dbgi (0x12) at {dbgi_start}, got {peek2[0]:#x} - stopping")
            errors += 1
            break

        cur = dbgi_start + dbgi_total

h264_size = os.path.getsize(OUTPUT_H264)
print(f"\nExtracted {frames_found} frames ({idr_found} IDR)")
print(f"H.264 file: {h264_size:,} bytes ({h264_size/1024/1024:.1f} MB)")
if errors:
    print(f"Errors: {errors}")

if frames_found == 0:
    print("ERROR: No frames extracted!")
    sys.exit(1)

# ---- Mux into MP4 using ffmpeg ----
print(f"\nMuxing into {OUTPUT_MP4} ...")
fps = f"{TIMESCALE}/{FRAME_DUR}"
cmd = [
    'ffmpeg', '-y',
    '-framerate', fps,
    '-i', OUTPUT_H264,
    '-c:v', 'copy',
    '-movflags', '+faststart',
    OUTPUT_MP4
]
print(f"  Running: {' '.join(cmd)}")
result = subprocess.run(cmd, capture_output=True, text=True)
if result.returncode != 0:
    print("ffmpeg stderr:", result.stderr[-2000:])
    sys.exit(1)

out_size = os.path.getsize(OUTPUT_MP4)
print(f"\nDone! Output: {OUTPUT_MP4} ({out_size:,} bytes / {out_size/1024/1024:.1f} MB)")

# Verify with ffprobe
print("\nVerifying output...")
vresult = subprocess.run(
    ['ffprobe', '-v', 'error', '-show_format', '-show_streams',
     '-of', 'compact', OUTPUT_MP4],
    capture_output=True, text=True
)
print(vresult.stdout[:1000])
