# /// script
# requires-python = ">=3.9"
# dependencies = ["Pillow>=10"]
# ///
"""Turn poster artwork of any size or shape into images sized for the Pandorum poster frames.

The in-world frame is 2.00 m wide x 2.96 m tall and the shader stretches whatever it gets
to fill it, so every output is made exactly that shape. VRChat keeps downloaded images
uncompressed (4 bytes per pixel, plus a third more for mipmaps), so sizing them to the
frame also cuts their memory use a lot.

Run from the repo root (uv installs Pillow on first run):

    uv run tools/make_posters.py                  # source/*  ->  LivePosters/poster1.png ...
    uv run tools/make_posters.py --dry-run        # show what would happen, write nothing
    uv run tools/make_posters.py --out preview    # write somewhere else to review first
    uv run tools/make_posters.py --fit cover      # crop to fill instead of blurred bars

Posters are numbered in natural filename order, so prefix sources with 01, 02, ...
Tag a filename to override the fit for just that poster, e.g.
    "03 Night Market [cover-top].png"   crop to fill, keep the top
    "07 Lineup [contain].jpg"           whole image, blurred bars
    "12 Logo [contain-black].png"       whole image, solid black bars
    "15 Already sized [stretch].png"    resize to the frame shape, no bars or crop
"""

import argparse
import re
import sys
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageCms, ImageEnhance, ImageFilter, ImageOps

MAX_POSTERS = 20                 # the world has URLs for poster1.png .. poster20.png
FRAME_W, FRAME_H = 2.00, 2.96    # metres, measured from the poster quad in the scene
SOURCE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
TAG_RE = re.compile(r"\[(contain|cover|stretch)(?:-(top|center|bottom|black|white|blur))?\]", re.I)


def natural_key(path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", path.name)]


def parse_frame(text):
    w, h = (float(v) for v in text.lower().split("x"))
    if w <= 0 or h <= 0:
        raise argparse.ArgumentTypeError("frame sides must be positive")
    return w / h


def load_rgb(path):
    img = Image.open(path)
    img.seek(0)                          # first frame of animated GIF/WebP
    img = ImageOps.exif_transpose(img)   # phone photos are often stored sideways
    if img.mode in ("P", "PA", "LA", "La", "I;16"):
        img = img.convert("RGBA")

    icc = img.info.get("icc_profile")
    if icc:                              # e.g. Display P3 phone exports -> sRGB
        try:
            src = ImageCms.ImageCmsProfile(BytesIO(icc))
            img = ImageCms.profileToProfile(img.convert("RGBA" if "A" in img.getbands() else "RGB"),
                                            src, ImageCms.createProfile("sRGB"))
        except (ImageCms.PyCMSError, OSError):
            pass                         # unreadable profile: treat as sRGB

    if "A" in img.getbands():
        rgba = img.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (0, 0, 0))
        flat.paste(rgba, mask=rgba.getchannel("A"))
        return flat
    return img.convert("RGB")


def fit_image(img, size, fit, option):
    w, h = size
    if fit == "stretch":
        return img.resize(size, Image.LANCZOS)

    if fit == "cover":
        centering = {"top": (0.5, 0.0), "bottom": (0.5, 1.0)}.get(option, (0.5, 0.5))
        return ImageOps.fit(img, size, Image.LANCZOS, centering=centering)

    # contain: whole image, bars filled with a colour or a blurred, dimmed copy of itself
    inner = ImageOps.contain(img, size, Image.LANCZOS)
    if option in ("black", "white"):
        canvas = Image.new("RGB", size, (0, 0, 0) if option == "black" else (255, 255, 255))
    else:
        canvas = ImageOps.fit(img, size, Image.LANCZOS)
        canvas = canvas.filter(ImageFilter.GaussianBlur(max(w, h) / 25))
        canvas = ImageEnhance.Brightness(canvas).enhance(0.55)
    canvas.paste(inner, ((w - inner.width) // 2, (h - inner.height) // 2))
    return canvas


def vram_mb(w, h):
    return w * h * 4 * 4 / 3 / 1024 / 1024   # RGBA32 + mip chain


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", type=Path, default=Path("source"), help="folder of artwork (default: source)")
    ap.add_argument("--out", type=Path, default=Path("LivePosters"), help="output folder (default: LivePosters)")
    ap.add_argument("--height", type=int, default=1024, help="output height in px (default: 1024)")
    ap.add_argument("--frame", type=parse_frame, default=FRAME_W / FRAME_H, metavar="WxH",
                    help=f"frame size or ratio, e.g. 2x2.96 (default: {FRAME_W}x{FRAME_H})")
    ap.add_argument("--fit", choices=["contain", "cover", "stretch"], default="contain",
                    help="default fit when a filename has no [tag] (default: contain)")
    ap.add_argument("--fill", choices=["blur", "black", "white"], default="blur",
                    help="bar fill for contain (default: blur)")
    ap.add_argument("--gravity", choices=["top", "center", "bottom"], default="center",
                    help="which part to keep for cover (default: center)")
    ap.add_argument("--tolerance", type=float, default=0.03,
                    help="aspect difference treated as 'already the right shape' (default: 0.03)")
    ap.add_argument("--allow-upscale", action="store_true", help="enlarge small artwork to --height")
    ap.add_argument("--write-count", action="store_true", help="also write postercount.txt next to --out")
    ap.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    args = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")

    if not args.source.is_dir():
        sys.exit(f"Source folder not found: {args.source}  (put artwork there, or pass --source)")
    if args.source.resolve() == args.out.resolve():
        sys.exit("--source and --out must be different folders; originals are never overwritten.")

    sources = sorted((p for p in args.source.iterdir() if p.suffix.lower() in SOURCE_EXTS), key=natural_key)
    if not sources:
        sys.exit(f"No images in {args.source}")
    if len(sources) > MAX_POSTERS:
        print(f"! {len(sources)} images found; the world only has {MAX_POSTERS} poster URLs. Using the first {MAX_POSTERS}.")
        sources = sources[:MAX_POSTERS]

    aspect = args.frame
    if not args.dry_run:
        args.out.mkdir(parents=True, exist_ok=True)

    total_new = total_old = 0.0
    print(f"Frame aspect {aspect:.3f} (w/h), target height {args.height}px\n")
    for i, src_path in enumerate(sources, 1):
        img = load_rgb(src_path)
        sw, sh = img.size

        tag = TAG_RE.search(src_path.stem)
        fit = tag.group(1).lower() if tag else args.fit
        option = (tag.group(2) or "").lower() if tag else ""
        if not option and fit != "stretch":
            option = args.gravity if fit == "cover" else args.fill
        src_aspect = sw / sh
        if not tag and abs(src_aspect - aspect) / aspect <= args.tolerance:
            fit, option = "stretch", ""          # close enough: no bars, no crop

        # Output height: target, unless that would just enlarge a small source
        if fit == "contain":
            needed = sh if src_aspect <= aspect else round(sw / aspect)
        elif fit == "cover":
            needed = sh if src_aspect >= aspect else round(sw / aspect)
        else:
            needed = sh
        out_h = args.height if args.allow_upscale else min(args.height, needed)
        out_size = (max(1, round(out_h * aspect)), out_h)

        out_img = fit_image(img, out_size, fit, option)
        out_path = args.out / f"poster{i}.png"
        buf = BytesIO()
        out_img.save(buf, "PNG", optimize=True)   # no metadata or colour profile carried over
        if not args.dry_run:
            out_path.write_bytes(buf.getvalue())

        total_old += vram_mb(sw, sh)
        total_new += vram_mb(*out_size)
        mode = fit + (f"-{option}" if option else "")
        too_big = "  (source over 2048px: VRChat would refuse it as-is)" if max(sw, sh) > 2048 else ""
        print(f"poster{i:<3} {src_path.name[:38]:<38} {sw}x{sh} -> {out_size[0]}x{out_size[1]} {mode:<15} "
              f"{len(buf.getvalue()) / 1024:6.0f} KB  {vram_mb(*out_size):4.1f} MB in VRAM{too_big}")

    print(f"\n{len(sources)} posters: ~{total_new:.0f} MB of VRAM in-world (sources as-is: ~{total_old:.0f} MB)")
    if args.write_count and args.out.name != "LivePosters":
        print("--write-count only applies when writing to LivePosters; postercount.txt left unchanged.")
    elif args.write_count and not args.dry_run:
        (args.out.parent / "postercount.txt").write_text(f"{len(sources)}\n")
        print(f"Wrote postercount.txt = {len(sources)}")
    else:
        print(f"postercount.txt left unchanged; set it to {len(sources)} to show all of these.")
    leftovers = [p.name for p in args.out.glob("poster*.png")
                 if p.stem[6:].isdigit() and int(p.stem[6:]) > len(sources)] if args.out.is_dir() else []
    if leftovers:
        print(f"Older files above poster{len(sources)} were left in place: {', '.join(sorted(leftovers, key=lambda n: int(n[6:-4])))}")
    if args.dry_run:
        print("Dry run: nothing was written.")


if __name__ == "__main__":
    main()
