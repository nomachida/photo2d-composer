"""Place an illustration on an original photograph using linear-light source-over."""

import argparse
import io
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageCms, ImageOps, PngImagePlugin


def read_image(path):
    with Image.open(path) as opened:
        image = ImageOps.exif_transpose(opened)
    if image.mode not in ("1", "L", "LA", "P", "RGB", "RGBA"):
        raise ValueError(f"{path}: unsupported mode {image.mode}; supply an 8-bit sRGB image")
    return image


def read_color(path):
    image = read_image(path)
    rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A")
    rgb = rgba.convert("RGB")
    profile = image.info.get("icc_profile")
    if profile:
        try:
            source_profile = ImageCms.ImageCmsProfile(io.BytesIO(profile))
            profile_space = source_profile.profile.xcolor_space.strip()
            color = image.convert("L") if profile_space == "GRAY" and image.mode in ("1", "L", "LA") else rgb
            rgb = ImageCms.profileToProfile(color, source_profile, ImageCms.createProfile("sRGB"),
                                            outputMode="RGB")
        except (ImageCms.PyCMSError, OSError, ValueError) as exc:
            raise ValueError(f"{path}: cannot convert embedded color profile to sRGB: {exc}") from exc
    return rgb, alpha


def read_mask(path, size):
    image = read_image(path)
    if image.size != size:
        raise ValueError(f"{path}: mask size {image.size} must match {size} after EXIF orientation")
    if image.mode in ("1", "L") and "transparency" not in image.info:
        return image.convert("L")
    red, green, blue, alpha = image.convert("RGBA").split()
    if (alpha.getextrema()[0] != 255 or ImageChops.difference(red, green).getbbox()
            or ImageChops.difference(red, blue).getbbox()):
        raise ValueError(f"{path}: a mask must be opaque grayscale, with equal RGB channels")
    return red


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("width must be at least one pixel")
    return number


def encode_srgb(linear):
    linear = np.clip(linear, 0, 1)
    encoded = np.where(linear <= 0.0031308, 12.92 * linear,
                       1.055 * np.power(linear, 1 / 2.4) - 0.055)
    return Image.fromarray(np.floor(encoded * 255 + 0.5).astype(np.uint8))


def composite(args):
    plate, plate_alpha = read_color(args.plate)
    if plate_alpha.getextrema()[0] != 255:
        raise ValueError("plate must be opaque")
    subject, subject_alpha = read_color(args.subject)
    if subject_alpha.getextrema()[0] == 255 and args.matte is None:
        raise ValueError("opaque subject requires a subject-space --matte")
    alpha = np.asarray(subject_alpha, dtype=np.float32) / 255
    if args.matte is not None:
        alpha *= np.asarray(read_mask(args.matte, subject.size), dtype=np.float32) / 255
    shadow = read_mask(args.shadow, plate.size) if args.shadow else None
    occlusion = read_mask(args.occlusion, plate.size) if args.occlusion else None

    width = args.width or subject.width
    height = max(1, (subject.height * width + subject.width // 2) // subject.width)
    left, top = max(0, args.x), max(0, args.y)
    right, bottom = min(plate.width, args.x + width), min(plate.height, args.y + height)
    subject_visible = left < right and top < bottom
    if not subject_visible and shadow is None:
        return plate
    resampling = {"lanczos": Image.Resampling.LANCZOS, "bilinear": Image.Resampling.BILINEAR}[args.resample]

    # Resample only the visible part, even if the placed canvas extends far outside the plate.
    def place_plane(plane):
        if width == subject.width:
            return plane[top - args.y:bottom - args.y, left - args.x:right - args.x]
        source_box = ((left - args.x) * subject.width / width,
                      (top - args.y) * subject.height / height,
                      (right - args.x) * subject.width / width,
                      (bottom - args.y) * subject.height / height)
        scaled = Image.fromarray(plane).resize((right - left, bottom - top), resampling, box=source_box)
        return np.asarray(scaled)

    area = (0, 0, plate.width, plate.height) if shadow else (left, top, right, bottom)
    if subject_visible:
        placed_alpha = np.clip(place_plane(alpha), 0, 1)
        rows = slice(top - area[1], bottom - area[1])
        cols = slice(left - area[0], right - area[0])
    transmittance = 1 - np.asarray(shadow, dtype=np.float32) / 255 if shadow else None
    visible = 1 - np.asarray(occlusion.crop(area), dtype=np.float32) / 255 if occlusion else None
    levels = np.arange(256, dtype=np.float32) / 255
    linear = np.where(levels <= 0.04045, levels / 12.92, ((levels + 0.055) / 1.055) ** 2.4)
    result = []
    for channel in "RGB":
        base = linear[np.asarray(plate.getchannel(channel).crop(area))]
        mixed = base * transmittance if shadow else base.copy()
        if subject_visible:
            premultiplied = linear[np.asarray(subject.getchannel(channel))] * alpha
            placed_color = np.clip(place_plane(premultiplied), 0, placed_alpha)
            mixed[rows, cols] = placed_color + mixed[rows, cols] * (1 - placed_alpha)
        if occlusion:
            mixed = base + (mixed - base) * visible
        result.append(encode_srgb(mixed))
    plate.paste(Image.merge("RGB", result), area)
    return plate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plate", type=Path, help="opaque background photograph")
    parser.add_argument("subject", type=Path, help="straight-alpha illustration, or opaque art with --matte")
    parser.add_argument("out", type=Path, help="new lossless sRGB PNG path")
    parser.add_argument("--x", type=int, default=0, help="left of transformed subject canvas in plate pixels (default 0)")
    parser.add_argument("--y", type=int, default=0, help="top of transformed subject canvas in plate pixels (default 0)")
    parser.add_argument("--width", type=positive_int, help="subject canvas width in pixels; preserves aspect ratio")
    parser.add_argument("--resample", choices=("lanczos", "bilinear"), default="lanczos",
                        help="resize filter: lanczos (default), or bilinear for edges prone to ringing")
    parser.add_argument("--matte", type=Path, help="subject-space grayscale mask; white keeps subject alpha")
    parser.add_argument("--shadow", type=Path, help="plate-space grayscale shadow under subject; black unchanged, white fully dark")
    parser.add_argument("--occlusion", type=Path, help="plate-space grayscale mask; white restores original plate, including over shadow")
    args = parser.parse_args()
    try:
        if args.out.suffix.lower() != ".png":
            raise ValueError("output must have the .png extension")
        if args.out.exists():
            raise FileExistsError(f"output already exists: {args.out}")
        image = composite(args)
        image.info.clear()
        metadata = PngImagePlugin.PngInfo()
        metadata.add(b"sRGB", bytes([0]))
        stream = args.out.open("xb")
        try:
            with stream:
                image.save(stream, format="PNG", pnginfo=metadata)
        except BaseException:
            args.out.unlink(missing_ok=True)
            raise
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    main()
