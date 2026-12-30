from PIL import Image, ImageDraw

from .map import draw_marker
from .widgets import Widget


class SimpleChart(Widget):

    def __init__(
            self,
            value,
            font=None,
            filled=False,
            height=64,
            width=None,
            marker_time_fn=None,
            window_tick_ms=100,
            marker_size=4,
            bg=(0, 0, 0, 170),
            fill=(91, 113, 146),
            line=(255, 255, 255),
            text=(255, 255, 255),
            smooth=1,
            fill_future=None,
            marker_index_fn=None,
    ):
        self.value = value
        self.filled = filled
        self.font = font
        self.height = height
        self.width = width
        self.marker_time_fn = marker_time_fn
        self.marker_index_fn = marker_index_fn
        self.window_tick_ms = window_tick_ms
        self.marker_size = marker_size
        self.fill = fill
        self.bg = bg
        self.line = line
        self.text = text
        self.smooth = smooth
        self.fill_future = fill_future

        self.view = None
        self.chart_image = None  # cached body without marker
        self.past_chart_image = None

        # state preserved between frames for smooth marker interpolation
        self._data = None
        self._n = 0
        self._x_first = 0
        self._x_last = 0
        self._x_scale = 1.0
        self._min_val = 0
        self._scale_y = 1.0

    # ------------------------------------------------------------------
    # helpers (use stored state so they work outside the cache block)
    # ------------------------------------------------------------------

    def _x_pos(self, idx):
        return (idx - self._x_first) * self._x_scale

    def _y_pos(self, val):
        return self.height - 1 - (val - self._min_val) * self._scale_y

    # ------------------------------------------------------------------

    def draw(self, image: Image, draw: ImageDraw):
        view = self.value()

        if not (self.view and self.view.version == view.version):
            self.view = view
            data = view.data
            if self.smooth > 1:
                half = self.smooth // 2
                smoothed = []
                for i in range(len(data)):
                    seg = [v for v in data[max(0, i - half):i + half + 1] if v is not None]
                    smoothed.append(sum(seg) / len(seg) if seg else None)
                data = smoothed
            n = len(data)
            render_width = self.width if self.width is not None else n
            size = (render_width, self.height)
            self.chart_image = Image.new("RGBA", size, self.bg)

            values = [v for v in data if v is not None]
            max_val = max(values, default=0)
            min_val = min(values, default=0)
            range_val = max(max_val - min_val, 1)

            # store state needed for per-frame marker drawing
            self._data = data
            self._n = n
            self._min_val = min_val
            self._scale_y = size[1] / (range_val * 1.1)

            filtered = [(i, y) for i, y in enumerate(data) if y is not None]

            if self.width is not None and filtered:
                self._x_first = filtered[0][0]
                self._x_last = filtered[-1][0]
                span = render_width - 1 if self.marker_index_fn is not None else render_width
                self._x_scale = span / max(self._x_last - self._x_first, 1)
            else:
                self._x_first = 0
                self._x_last = n - 1
                self._x_scale = render_width / n if n > 0 else 1

            points = [(self._x_pos(i), self._y_pos(y)) for i, y in filtered]
            if self.fill_future is not None:
                self.past_chart_image = self.chart_image.copy()
                self._draw_profile(self.past_chart_image, points, self.fill, self.line, min_val, max_val)
                self._draw_profile(self.chart_image, points, self.fill_future, self.fill_future, min_val, max_val)
            else:
                self._draw_profile(self.chart_image, points, self.fill, self.line, min_val, max_val)

        # draw marker every frame with sub-tick interpolation for smooth movement
        if self._data is not None:
            if self.marker_index_fn is not None:
                marker_frac_idx = self.marker_index_fn()
            elif self.marker_time_fn is not None:
                raw_ms = self.marker_time_fn()
                frac = (raw_ms % self.window_tick_ms) / self.window_tick_ms
                marker_frac_idx = self._n // 2 + frac
            else:
                marker_frac_idx = float(self._n // 2)

            # clamp to the actual data range so the marker never escapes the chart
            marker_frac_idx = max(float(self._x_first), min(float(self._x_last), marker_frac_idx))

            lo = int(marker_frac_idx)
            hi = min(lo + 1, self._x_last)
            t = marker_frac_idx - lo
            data = self._data

            if 0 <= lo < self._n and 0 <= hi < self._n \
                    and data[lo] is not None and data[hi] is not None:
                y_val = data[lo] * (1 - t) + data[hi] * t
            elif 0 <= lo < self._n and data[lo] is not None:
                y_val = data[lo]
            elif 0 <= hi < self._n and data[hi] is not None:
                y_val = data[hi]
            else:
                y_val = None

            marker_x = self._x_pos(marker_frac_idx)
            if self.past_chart_image is None:
                image.alpha_composite(self.chart_image, (0, 0))
            else:
                # Split both colors at the same interpolated position as the marker.
                width, height = self.chart_image.size
                split = max(0, min(width, int(marker_x) + 1))
                if split > 0:
                    image.alpha_composite(self.past_chart_image, (0, 0), (0, 0, split, height))
                if split < width:
                    image.alpha_composite(self.chart_image, (split, 0), (split, 0, width, height))

            if y_val is not None:
                draw_marker(draw, (marker_x, self._y_pos(y_val)), self.marker_size, fill=(255, 0, 0))

    def _draw_profile(self, image, points, fill, line, min_val, max_val):
        chart_draw = ImageDraw.Draw(image)
        if len(points) >= 2:
            if self.filled:
                baseline = self.height - 1
                poly = points + [(points[-1][0], baseline), (points[0][0], baseline)]
                chart_draw.polygon(poly, fill=fill)
            chart_draw.line(points, width=2, fill=line)

        if self.font:
            chart_draw.text((10, 4), f"{max_val:.0f}", font=self.font, fill=self.text,
                            stroke_width=2, stroke_fill=(0, 0, 0), anchor="lt")
            chart_draw.text((10, self.height - 10), f"{min_val:.0f}", font=self.font, fill=self.text,
                            stroke_width=2, stroke_fill=(0, 0, 0), anchor="lb")
