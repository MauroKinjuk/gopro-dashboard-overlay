#!/usr/bin/env python3

import argparse
import os
import pathlib
import random
import sys
from datetime import timedelta
from time import sleep
from xml.etree import ElementTree

# Use local source code instead of installed package
script_dir = pathlib.Path(__file__).parent
project_root = script_dir.parent
sys.path.insert(0, str(project_root))

from PIL import Image, ImageDraw
try:
    import tkinter as tk
    from PIL import ImageTk
    PREVIEW_AVAILABLE = True
except ImportError:
    PREVIEW_AVAILABLE = False
from pint import DimensionalityError

from gopro_overlay import fake, geo, timeseries_process
from gopro_overlay.arguments import default_config_location
from gopro_overlay.assertion import assert_file_exists
from gopro_overlay.config import Config
from gopro_overlay.dimensions import dimension_from, Dimension
from gopro_overlay.ffmpeg import FFMPEG
from gopro_overlay.ffmpeg_gopro import FFMPEGGoPro
from gopro_overlay.font import load_font
from gopro_overlay.framemeta_gpmd import LoadFlag
from gopro_overlay.geo import MapRenderer, api_key_finder, MapStyler
from gopro_overlay.framemeta_gpx import timeseries_to_framemeta
from gopro_overlay.layout import Overlay
from gopro_overlay.layout_xml import layout_from_xml, load_xml_layout
from gopro_overlay.loading import GoproLoader, load_external
from gopro_overlay.log import log
from gopro_overlay.privacy import NoPrivacyZone
from gopro_overlay.timeunits import timeunits
from gopro_overlay.units import units
from gopro_overlay.widgets.widgets import SimpleFrameSupplier


def load_frame(ffmpeg_gopro: FFMPEGGoPro, filepath: pathlib.Path, size: Dimension, at_time=timeunits(seconds=2)):
    return Image.frombytes(mode="RGBA", size=size.tuple(), data=ffmpeg_gopro.load_frame(filepath, at_time))


# Zonas tapadas por la UI de la app (fracciones de ancho/alto: x0, y0, x1, y1)
# Fuentes: Google Ads vertical safe zones (Shorts), Meta Ads Guide (Reels),
# plantilla In-Feed de TikTok (medida) y mediciones de posts orgánicos.
GUIDE_PRESETS = {
    # YouTube Shorts - guía oficial de Google Ads (la más restrictiva, incluye CTA)
    "shorts": [
        (0.00, 0.00, 1.00, 288 / 1920),      # top 288
        (0.00, 1 - 672 / 1920, 1.00, 1.00),  # bottom 672
        (0.00, 0.00, 48 / 1080, 1.00),       # left 48
        (1 - 192 / 1080, 0.00, 1.00, 1.00),  # right 192
    ],
    # Instagram Reels - Meta Ads Guide: 14% top, 35% bottom, 6% lados
    "reels": [
        (0.00, 0.00, 1.00, 269 / 1920),
        (0.00, 1 - 672 / 1920, 1.00, 1.00),
        (0.00, 0.00, 65 / 1080, 1.00),
        (1 - 65 / 1080, 0.00, 1.00, 1.00),
    ],
    # TikTok In-Feed - medido de su plantilla oficial
    "tiktok": [
        (0.00, 0.00, 1.00, 240 / 1920),            # top 240
        (0.00, 1 - 660 / 1920, 1.00, 1.00),        # bottom 660
        (0.00, 0.00, 120 / 1080, 1.00),            # left 120
        (1 - 120 / 1080, 0.00, 1.00, 840 / 1920),  # right 120 (parte alta)
        (1 - 300 / 1080, 840 / 1920, 1.00, 1.00),  # right 300 (zona de botones)
    ],
    # Posts orgánicos medidos (sin anuncios): Reels ~220/360, TikTok ~160/380
    "organic": [
        (0.00, 0.00, 1.00, 220 / 1920),             # top 220
        (0.00, 1 - 380 / 1920, 1.00, 1.00),         # bottom 380
        (0.00, 0.00, 65 / 1080, 1.00),              # left 65
        (1 - 65 / 1080, 0.00, 1.00, 1250 / 1920),   # right 65 (parte alta)
        (1 - 140 / 1080, 1250 / 1920, 1.00, 1.00),  # right 140 (rail de botones)
    ],
    # Intersección de las guías de ads (safe en las tres plataformas)
    "all": [
        (0.00, 0.00, 1.00, 288 / 1920),
        (0.00, 1 - 672 / 1920, 1.00, 1.00),
        (0.00, 0.00, 120 / 1080, 1.00),
        (1 - 192 / 1080, 0.00, 1.00, 840 / 1920),
        (1 - 300 / 1080, 840 / 1920, 1.00, 1.00),
    ],
}


def draw_guides(frame: Image.Image, preset: str):
    w, h = frame.size
    layer = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    for x0, y0, x1, y1 in GUIDE_PRESETS[preset]:
        box = (int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h))
        draw.rectangle(box, fill=(255, 60, 60, 60), outline=(255, 60, 60, 200), width=2)
    frame.alpha_composite(layer)


class PreviewWindow:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Layout Preview")
        self.label = tk.Label(self.root)
        self.label.pack()
        self.tk_image = None

    def alive(self):
        try:
            return self.root.winfo_exists()
        except tk.TclError:
            return False

    def show(self, image: Image.Image):
        w, h = image.size
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        max_w = int(screen_w * 0.9)
        max_h = int(screen_h * 0.9)

        if w > max_w or h > max_h:
            scale = min(max_w / w, max_h / h)
            image = image.resize((int(w * scale), int(h * scale)), Image.LANCZOS)

        self.tk_image = ImageTk.PhotoImage(image)
        self.label.configure(image=self.tk_image)
        self.root.update()

    def tick(self):
        if self.alive():
            self.root.update()


if __name__ == "__main__":

    parser = argparse.ArgumentParser(description="Continually parse a layout file, and render a frame")
    parser.add_argument("--ffmpeg-dir", type=pathlib.Path,
                        help="Directory where ffmpeg/ffprobe located, default=Look in PATH")

    parser.add_argument("file", type=pathlib.Path, help="Input layout file")

    parser.add_argument("--map-style", choices=geo.available_map_styles(), default="osm", help="Style of map to render")
    parser.add_argument("--map-api-key", help="API Key for map provider, if required (default OSM doesn't need one)")
    parser.add_argument("--config-dir", help="Location of config files (api keys, profiles, ...)", type=pathlib.Path,
                        default=default_config_location)
    parser.add_argument("--cache-dir", help="Location of caches (map tiles, ...)", type=pathlib.Path,
                        default=default_config_location)

    parser.add_argument("--font", help="Selects a font", default="Roboto-Medium.ttf")
    parser.add_argument("--overlay-size", default="1920x1080", help="Size of frame, XxY, e.g. 1920x1080")
    parser.add_argument("--gopro", type=pathlib.Path, help="Use gopro video to supply a background image / journey")
    parser.add_argument("--gpx", type=pathlib.Path, help="Use GPX/FIT file to supply real journey data")
    parser.add_argument("--guides", choices=sorted(GUIDE_PRESETS), default=None,
                        help="Overlay unsafe-zone guides for a platform preset")

    args = parser.parse_args()

    config_dir = args.config_dir
    config_dir.mkdir(exist_ok=True)

    cache_dir = args.cache_dir
    cache_dir.mkdir(exist_ok=True)

    font = load_font(args.font)

    config_loader = Config(config_dir)
    key_finder = api_key_finder(config_loader, args)

    font = font.font_variant(size=16)

    layout_file: pathlib.Path = args.file

    rng = random.Random()
    rng.seed(12345)

    frame = None
    video_frame = None

    ffmpeg_gopro = FFMPEGGoPro(FFMPEG(args.ffmpeg_dir))

    if args.gpx:
        external_file = assert_file_exists(args.gpx)
        gpx_timeseries = load_external(external_file, units)

        log(f"GPX/FIT file: {gpx_timeseries.min} -> {gpx_timeseries.max}")

        dimensions = dimension_from(args.overlay_size)
        timeseries = timeseries_to_framemeta(gpx_timeseries, units)

        timeseries.process_deltas(timeseries_process.calculate_speeds(), skip=30)
        timeseries.process(timeseries_process.calculate_odo())
        timeseries.process_deltas(timeseries_process.calculate_gradient(), skip=30)

    elif args.gopro:
        inputpath = assert_file_exists(args.gopro)

        loader = GoproLoader(
            ffmpeg_gopro=ffmpeg_gopro,
            units=units,
            flags={LoadFlag.ACCL, LoadFlag.CORI, LoadFlag.GRAV},
        )

        gopro = loader.load(inputpath)

        dimensions = gopro.recording.video.dimension
        timeseries = gopro.framemeta

        timeseries.process_deltas(timeseries_process.calculate_speeds(), skip=18 * 3)
        timeseries.process(timeseries_process.calculate_odo())
        timeseries.process_accel(timeseries_process.calculate_accel(), skip=18 * 3)
        timeseries.process_deltas(timeseries_process.calculate_gradient(), skip=18 * 3)

        video_frame = load_frame(ffmpeg_gopro, inputpath, gopro.recording.video.dimension, timeseries.mid)

    else:
        dimensions = dimension_from(args.overlay_size)
        timeseries = fake.fake_framemeta(timedelta(minutes=5), step=timedelta(seconds=1), rng=rng, point_step=0.0001)

    with MapRenderer(
            cache_dir=cache_dir,
            styler=MapStyler(api_key_finder=key_finder)
    ).open(args.map_style) as renderer:

        last_updated = None
        preview = None

        while True:
            needs_preview_update = False
            if not layout_file.exists():
                log(f"Layout file not found: {layout_file}")
                sleep(1)
            else:
                updated = os.stat(layout_file).st_mtime

                if updated != last_updated:
                    last_updated = updated

                    try:
                        layout = layout_from_xml(load_xml_layout(args.file), renderer, timeseries, font,
                                                 NoPrivacyZone())

                        overlay = Overlay(
                            framemeta=timeseries,
                            create_widgets=layout
                        )

                        supplier = SimpleFrameSupplier(dimensions)
                        frame = overlay.draw(timeseries.mid, supplier.drawing_frame())

                        if video_frame is not None:
                            frame = Image.alpha_composite(video_frame, frame)

                        if args.guides:
                            draw_guides(frame, args.guides)

                        frame.save("frame.png")
                        log("Saved Image")
                        needs_preview_update = True

                    except IOError as e:
                        log(f"Unable to load {layout_file}: {e}")
                    except ElementTree.ParseError as e:
                        log(f"Unable to load {layout_file}: XML Parsing Error: {e}")
                    except DimensionalityError as e:
                        log(f"Unable to load {layout_file}: Unit Conversion: {e}")
                    except ValueError as e:
                        log(f"Unable to load {layout_file}: {e}")

            sleep(0.1)

            if PREVIEW_AVAILABLE and frame is not None:
                if preview is None or not preview.alive():
                    try:
                        preview = PreviewWindow()
                    except Exception as e:
                        log(f"Unable to create preview: {e}")
                        preview = None
                if preview is not None:
                    try:
                        if needs_preview_update:
                            preview.show(frame)
                        else:
                            preview.tick()
                    except Exception as e:
                        log(f"Unable to update preview: {e}")
                        preview = None
