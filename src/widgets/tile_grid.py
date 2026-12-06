import math
import random
from pathlib import Path
from typing import TYPE_CHECKING

import pygame
from pygame import K_LEFT, K_RIGHT, K_UP, Rect, Surface

from nodes import NodeRect
from ttypes.tilemap import TypeObject, TypeTile
from utils.context_dispatch import ContextKind, PropertyContext
from utils.tile_anim import (
    MODE_RANDOM_START,
    clip_frame_at,
    clip_phase_for_cell,
    resolve_clip_sheet,
)
from widgets.particle_system import MAX_DT, ParticlePreview
from widgets.ui.drag_tracker import DragTracker
from widgets.ui.theme import COLORS, FONTS
from widgets.ui.tool_manager import ToolKind

if TYPE_CHECKING:
    from editor import Editor


class TileGrid:
    def __init__(self, editor: "Editor", rect: Rect):
        self.editor = editor
        self.rect = rect

        self.scroll_x = 0
        self.scroll_y = 0
        self.scroll_speed = 40

        from widgets.ui.scrollbar import Scrollbar

        self._h_scroll = Scrollbar("horizontal", on_scroll=self._on_h_scroll)
        self._v_scroll = Scrollbar("vertical", on_scroll=self._on_v_scroll)

        self.is_panning = False
        self.pan_start_pos = (0, 0)
        self.pan_start_scroll = (0, 0)
        self.hover_cell: tuple[int, int] | None = None

        self.grid_color = COLORS.border_soft
        self.show_grid = True
        self.show_map_boundary = True

        self.eraser_size = 1
        self.zoom_level = 1.0
        self.min_zoom = 0.1
        self.max_zoom = 5.0

        self.brush_flip_h = False
        self.brush_flip_v = False

        self.font_status = FONTS.get_font(12)
        self.font_overlay = FONTS.get_bold_font(24)
        self._last_history_capture = 0

        self.last_eraser_adj_time = 0
        self.eraser_overlay_timer = 0
        self.adj_delay = 100

        self.selection_rect = None
        self.selection_start = None
        self.is_selecting = False
        self._rubber_moved = False
        self._rubber_start_px = (0, 0)

        self.is_moving = False
        self.move_delta = (0, 0)
        self.move_start_mouse = None
        self.move_origin_rect = None
        self._selection_pixel_offset = (0, 0)
        self._object_move_origins: dict[int, dict] = {}

        self.clipboard = None

        self._node_drag_state: str | None = None
        self._node_drag_handle: str | None = None
        self._node_original_rect = None
        self._node_drag_tracker = DragTracker()

        self._image_drag_state: str | None = None
        self._image_drag_handle: str | None = None
        self._image_original_rect: dict[str, int] | None = None
        self._image_drag_start: tuple[float, float] | None = None
        self._image_history_pending = False
        self._image_drag_target: tuple[bool, int | None] = (False, None)


        self._image_snap_hint: str | None = None
        self._image_placement_pid: int | None = None
        self._image_placement_layer = None
        self._image_cache: dict[str, Surface | None] = {}
        self._scaled_image_cache: dict[tuple[int, tuple[int, int], str | None], Surface] = {}
        self._tile_scale_cache: dict[tuple, Surface] = {}
        self._warned_unknown_clips: set[str] = set()

        self._particle_previews: dict[str, ParticlePreview] = {}
        self._last_preview_time: float = 0.0

        self._dice_preview_variant: int | None = None
        self._dice_preview_at: int = 0

        self.rect_fill_start: tuple[int, int] | None = None
        self.rect_fill_rect: tuple[int, int, int, int] | None = None

        self.line_start: tuple[int, int] | None = None
        self.line_end: tuple[int, int] | None = None

        self._cached_bounds: tuple[int, int, int, int] | None = None

    @property
    def tile_size(self):
        return self.editor.tilemap.tile_size

    @property
    def effective_tile_size(self):
        tw, th = self.editor.tilemap.tile_size
        rs = self.editor.tilemap.render_scale
        return (tw * rs, th * rs)

    def _is_pan_event(self, event) -> bool:
        return event.button == 2 or (event.button == 1 and self.editor.tool_manager.is_active(ToolKind.PAN))

    def screen_to_world(self, pos: tuple[int, int]) -> tuple[int, int]:
        wx = (pos[0] - self.rect.x) / self.zoom_level + self.scroll_x
        wy = (pos[1] - self.rect.y) / self.zoom_level + self.scroll_y

        return math.floor(wx), math.floor(wy)

    def get_grid_pos(self, pos: tuple[int, int]) -> tuple[int, int]:
        wx, wy = self.screen_to_world(pos)
        eff_w, eff_h = self.effective_tile_size
        return int(wx // eff_w), int(wy // eff_h)

    def world_rect_to_screen(self, x: float, y: float, w: float, h: float) -> Rect:
        """Screen rect of a world rect."""
        z = self.zoom_level
        x0 = round((x - self.scroll_x) * z + self.rect.x)
        y0 = round((y - self.scroll_y) * z + self.rect.y)
        x1 = round((x + w - self.scroll_x) * z + self.rect.x)
        y1 = round((y + h - self.scroll_y) * z + self.rect.y)
        return Rect(x0, y0, max(0, x1 - x0), max(0, y1 - y0))

    def cell_screen_rect(self, col: int, row: int) -> Rect:

        eff_w, eff_h = self.effective_tile_size
        return self.world_rect_to_screen(col * eff_w, row * eff_h, eff_w, eff_h)

    def cell_range_rect(self, x1: int, y1: int, x2: int, y2: int) -> Rect:

        eff_w, eff_h = self.effective_tile_size
        return self.world_rect_to_screen(x1 * eff_w, y1 * eff_h, (x2 - x1 + 1) * eff_w, (y2 - y1 + 1) * eff_h)

    def grid_line_x(self, col: int) -> int:

        eff_w, _ = self.effective_tile_size
        return round((col * eff_w - self.scroll_x) * self.zoom_level + self.rect.x)

    def grid_line_y(self, row: int) -> int:

        _, eff_h = self.effective_tile_size
        return round((row * eff_h - self.scroll_y) * self.zoom_level + self.rect.y)

    def _get_map_bounds(self) -> tuple[int, int, int, int]:
        if self._cached_bounds is not None:
            return self._cached_bounds

        tm = self.editor.tilemap
        eff_w, eff_h = self.effective_tile_size
        ox, oy = tm.offset
        mw, mh = tm.map_size

        world_min_x = ox * eff_w
        world_max_x = (ox + mw) * eff_w
        world_min_y = oy * eff_h
        world_max_y = (oy + mh) * eff_h

        self._cached_bounds = (world_min_x, world_max_x, world_min_y, world_max_y)
        return self._cached_bounds

    def invalidate_bounds_cache(self):

        self._cached_bounds = None
        minimap = getattr(getattr(self, "editor", None), "minimap", None)
        if minimap is not None:
            try:
                minimap.mark_dirty()
            except Exception:
                pass

    def invalidate_image_cache(self, _layer=None) -> None:

        self._image_cache.clear()
        self._scaled_image_cache.clear()
        self._tile_scale_cache.clear()

    TILE_SCALE_CACHE_MAX = 512

    def _scaled_tile(
        self,
        base_surf: Surface,
        src_rect: Rect,
        size: tuple[int, int],
        alpha: int | None = None,
    ) -> Surface:
        
        key = (
            id(base_surf),
            base_surf.get_size(),
            src_rect.x,
            src_rect.y,
            src_rect.w,
            src_rect.h,
            size[0],
            size[1],
            alpha,
        )
        hit = self._tile_scale_cache.get(key)
        if hit is not None:
            return hit
        scaled = pygame.transform.scale(base_surf.subsurface(src_rect), size)
        if alpha is not None:
            scaled.set_alpha(alpha)
        if len(self._tile_scale_cache) >= self.TILE_SCALE_CACHE_MAX:
            self._tile_scale_cache.pop(next(iter(self._tile_scale_cache)))
        self._tile_scale_cache[key] = scaled
        return scaled

    def _flipped_tile(
        self,
        base_surf: Surface,
        src_rect: Rect,
        flip_h: bool,
        flip_v: bool,
    ) -> Surface | None:
        
        if not base_surf.get_rect().contains(src_rect):
            return None
        key = (
            "flip",
            id(base_surf),
            base_surf.get_size(),
            src_rect.x,
            src_rect.y,
            src_rect.w,
            src_rect.h,
            flip_h,
            flip_v,
        )
        hit = self._tile_scale_cache.get(key)
        if hit is not None:
            return hit
        flipped = pygame.transform.flip(base_surf.subsurface(src_rect).copy(), flip_h, flip_v)
        if len(self._tile_scale_cache) >= self.TILE_SCALE_CACHE_MAX:
            self._tile_scale_cache.pop(next(iter(self._tile_scale_cache)))
        self._tile_scale_cache[key] = flipped
        return flipped

    def _on_h_scroll(self, val: float):
        world_min_x, _, _, _ = self._get_map_bounds()
        self.scroll_x = val + world_min_x
        self.clamp_scroll()
        self._update_scrollbar_ranges()

    def _on_v_scroll(self, val: float):
        _, _, world_min_y, _ = self._get_map_bounds()
        self.scroll_y = val + world_min_y
        self.clamp_scroll()
        self._update_scrollbar_ranges()

    def update(self):
        event_blocked = not self.editor.save_input.active
        if self.rect.collidepoint(pygame.mouse.get_pos()) and event_blocked:
            keys = pygame.key.get_pressed()

            if keys[K_LEFT]:
                self.scroll_x -= self.scroll_speed
            if keys[K_RIGHT]:
                self.scroll_x += self.scroll_speed
            if keys[K_UP]:
                self.scroll_y -= self.scroll_speed
            if keys[pygame.K_DOWN]:
                self.scroll_y += self.scroll_speed

            mods = pygame.key.get_mods()
            ctrl_held = mods & (pygame.KMOD_LCTRL | pygame.KMOD_RCTRL)
            meta_held = mods & (pygame.KMOD_LMETA | pygame.KMOD_RMETA)

            if ctrl_held or meta_held:
                current_time = pygame.time.get_ticks()
                if current_time - self.last_eraser_adj_time > self.adj_delay:
                    adj = 0

                    if keys[pygame.K_EQUALS] or keys[pygame.K_PLUS] or keys[pygame.K_KP_PLUS]:
                        adj = 1
                    elif keys[pygame.K_MINUS] or keys[pygame.K_KP_MINUS]:
                        adj = -1

                    if adj != 0:
                        self.eraser_size = max(1, min(100, self.eraser_size + adj))
                        self.last_eraser_adj_time = current_time
                        self.eraser_overlay_timer = 1500

        self.clamp_scroll()
        self._update_scrollbar_ranges()
        try:
            self._update_particle_previews()
        except Exception:
            import traceback

            traceback.print_exc()

    def _view_metrics(self):
        tm = self.editor.tilemap
        eff_w, eff_h = self.effective_tile_size
        map_w, map_h = tm.map_size
        mww = map_w * eff_w
        mwh = map_h * eff_h
        vww = self.rect.width / self.zoom_level
        vwh = self.rect.height / self.zoom_level
        return mww, mwh, vww, vwh

    def clamp_scroll(self):
        if not self.editor.tilemap.initialized:
            return
        mww, mwh, vww, vwh = self._view_metrics()
        world_min_x, world_max_x, world_min_y, world_max_y = self._get_map_bounds()

        min_x = world_min_x - vww
        max_x = world_max_x
        self.scroll_x = max(min_x, min(self.scroll_x, max_x))

        min_y = world_min_y - vwh
        max_y = world_max_y
        self.scroll_y = max(min_y, min(self.scroll_y, max_y))

    def _update_scrollbar_ranges(self):
        if not self.editor.tilemap.initialized:
            return
        sw = 12
        bw = 12
        self._v_scroll.rect = Rect(self.rect.right - sw, self.rect.y, sw, self.rect.h - bw)
        self._h_scroll.rect = Rect(self.rect.x, self.rect.bottom - bw, self.rect.width - sw, bw)
        mww, mwh, vww, vwh = self._view_metrics()
        world_min_x, world_max_x, world_min_y, world_max_y = self._get_map_bounds()

        span_x = max(vww, world_max_x - world_min_x)
        span_y = max(vwh, world_max_y - world_min_y)

        self._h_scroll.set_range(span_x, vww, self.scroll_x - world_min_x)
        self._v_scroll.set_range(span_y, vwh, self.scroll_y - world_min_y)

    ZOOM_STEPS_PER_OCTAVE = 12

    def _apply_zoom(self, new_zoom: float, center: tuple[int, int] | None = None) -> None:

        old_zoom = self.zoom_level
        new_zoom = max(self.min_zoom, min(self.max_zoom, new_zoom))
        if new_zoom == old_zoom:
            return
        if center is None:
            center = pygame.mouse.get_pos()
        wx = (center[0] - self.rect.x) / old_zoom + self.scroll_x
        wy = (center[1] - self.rect.y) / old_zoom + self.scroll_y
        self.zoom_level = new_zoom
        self.scroll_x = wx - (center[0] - self.rect.x) / new_zoom
        self.scroll_y = wy - (center[1] - self.rect.y) / new_zoom

    def zoom_by(self, delta: float, center: tuple[int, int] | None = None):
        """Zoom step for mouse wheel."""
        self._apply_zoom(self.zoom_level + delta, center)

    def zoom_by_steps(self, steps: int, center: tuple[int, int] | None = None) -> None:
        """Step zoom for buttons and keys."""
        if steps == 0:
            return
        index = round(math.log2(max(self.zoom_level, 1e-9)) * self.ZOOM_STEPS_PER_OCTAVE)
        self._apply_zoom(2.0 ** ((index + steps) / self.ZOOM_STEPS_PER_OCTAVE), center)

    def center_on_map(self):

        eff_w, eff_h = self.effective_tile_size
        tm = self.editor.tilemap
        ox, oy = tm.offset
        map_w, map_h = tm.map_size
        world_min_x = ox * eff_w
        world_max_x = (ox + map_w) * eff_w
        world_min_y = oy * eff_h
        world_max_y = (oy + map_h) * eff_h
        world_w = max(1, world_max_x - world_min_x)
        world_h = max(1, world_max_y - world_min_y)
        if world_w <= 0 or world_h <= 0:
            return
        view_w = self.rect.width / self.zoom_level
        view_h = self.rect.height / self.zoom_level
        self.scroll_x = world_min_x + world_w / 2 - view_w / 2
        self.scroll_y = world_min_y + world_h / 2 - view_h / 2

    def reset_view(self):
        self.zoom_level = 1.0
        self.center_on_map()

    def fit_to_map(self):
        eff_w, eff_h = self.effective_tile_size
        tm = self.editor.tilemap
        ox, oy = tm.offset
        map_w, map_h = tm.map_size
        world_min_x = ox * eff_w
        world_max_x = (ox + map_w) * eff_w
        world_min_y = oy * eff_h
        world_max_y = (oy + map_h) * eff_h
        world_w = max(1, world_max_x - world_min_x)
        world_h = max(1, world_max_y - world_min_y)
        if world_w <= 0 or world_h <= 0:
            return
        zoom_x = self.rect.width / world_w
        zoom_y = self.rect.height / world_h
        self.zoom_level = max(self.min_zoom, min(self.max_zoom, min(zoom_x, zoom_y)))
        self.center_on_map()

    def handle_event(self, event: pygame.event.Event) -> bool:
        if self._v_scroll.handle_event(event) or self._h_scroll.handle_event(event):
            return True
        if self.editor.node_editing_mode:
            return self._handle_node_event(event)

        if self.editor.show_nodes and self._handle_show_node_event(event):
            return True

        if self._handle_image_layer_event(event):
            return True

        mouse_pos = pygame.mouse.get_pos()
        is_hovering = self.rect.collidepoint(mouse_pos)
        if event.type == pygame.KEYDOWN:
            mods = pygame.key.get_mods()

            ctrl_held = mods & (pygame.KMOD_LCTRL | pygame.KMOD_RCTRL)
            meta_held = mods & (pygame.KMOD_LMETA | pygame.KMOD_RMETA)

            plain = not (ctrl_held or meta_held)

            if event.key == pygame.K_h and plain and (mods & pygame.KMOD_SHIFT):
                self.toggle_brush_flip("h")
                return True

            if event.key == pygame.K_v and plain and (mods & pygame.KMOD_SHIFT):
                self.toggle_brush_flip("v")
                return True

            if event.key == pygame.K_a and (ctrl_held or meta_held):
                if mods & pygame.KMOD_SHIFT:
                    self.create_alias_from_selection()
                    return True
                active_layer = self.editor.tilemap.layer_manager.get_active_layer()
                if active_layer and hasattr(self.editor, "autotiler"):
                    rules = getattr(self.editor.autotiler, "rules", [])
                    count = active_layer.autotile_layer(rules, self._autotile_props())
                    if count:
                        self.editor.notifications.success(f"Autotile complete: {count} tiles updated")
                    else:
                        self.editor.notifications.notify("No tiles updated (Already matched or no groups found)")
                return True

            if event.key == pygame.K_f and plain:
                if is_hovering and self.hover_cell:
                    self.flood_fill_at_hover()
                return True

            if event.key == pygame.K_g and plain:
                self.show_grid = not self.show_grid
                return True

            if event.key == pygame.K_v and plain:
                self.editor.tool_manager.toggle(ToolKind.SELECT)
                return True

            if event.key == pygame.K_b and plain:
                self.editor.tool_manager.deactivate()
                return True

            if event.key == pygame.K_r and plain:
                self.editor.tool_manager.toggle(ToolKind.RECT_FILL)
                return True

            if event.key == pygame.K_e and plain:
                self.editor.tool_manager.toggle(ToolKind.ERASER)
                return True

            if event.key == pygame.K_i and plain:
                self.editor.tool_manager.toggle(ToolKind.PICK)
                return True

            if event.key == pygame.K_t and plain:
                self.editor.toggle_dice_brush()
                return True

            if event.key == pygame.K_l and plain:
                self.editor.tool_manager.toggle(ToolKind.LINE)
                return True

            if event.key == pygame.K_q and plain:
                if is_hovering and self.hover_cell:
                    active_layer = self.editor.tilemap.layer_manager.get_active_layer()
                    if active_layer and self.hover_cell in active_layer.tiles:
                        tile = active_layer.tiles[self.hover_cell]
                        gid = self._get_group_for_tile(tile)
                        if gid:
                            self.editor.notifications.notify(f"Group: {gid}", color=(100, 200, 255))
                        else:
                            self.editor.notifications.notify("Group: None (No rule matches)", color=(200, 200, 200))
                    else:
                        self.editor.notifications.notify("No tile at cursor")
                return True

            if event.key == pygame.K_TAB and plain:
                if self.cycle_active_layer():
                    return True

            if event.key == pygame.K_c and (ctrl_held or meta_held):
                if self.selection_rect:
                    self.copy_selection()
                return True

            if event.key == pygame.K_x and (ctrl_held or meta_held):
                if self.selection_rect:
                    self.copy_selection()
                    self.editor.tilemap.capture_history("Cut Selection")
                    self.delete_selection()
                return True

            if event.key == pygame.K_v and (ctrl_held or meta_held):
                if self.clipboard and is_hovering and self.hover_cell:
                    self.editor.tilemap.capture_history("Paste")
                    self.paste_clipboard(self.hover_cell)
                return True

            if event.key in (pygame.K_DELETE, pygame.K_BACKSPACE):
                if self.selection_rect:
                    self.editor.tilemap.capture_history("Delete Selection")
                    self.delete_selection()
                return True

            if event.key == pygame.K_RETURN or event.key == pygame.K_KP_ENTER:
                if self.is_moving:
                    self.commit_move()
                elif self.selection_rect:
                    self.clear_selection()
                return True

            if event.key == pygame.K_ESCAPE:
                if self.is_moving:
                    self.cancel_move()
                elif self.selection_rect:
                    self.clear_selection()
                return True

        if event.type == pygame.MOUSEBUTTONDOWN:
            if self._is_pan_event(event) and is_hovering:
                self.is_panning = True
                self.pan_start_pos = mouse_pos
                self.pan_start_scroll = (self.scroll_x, self.scroll_y)
                return True

            if event.button == 1:
                if self.editor.tool_manager.is_active(ToolKind.SELECT):
                    if is_hovering:
                        if self.hover_cell:
                            if self.selection_rect and self._point_in_selection(self.hover_cell):
                                self._begin_move(mouse_pos)
                            else:
                                if self.editor.show_nodes:
                                    nm = getattr(self.editor, "node_manager", None)
                                    if nm and nm.nodes:
                                        node = self._get_node_at_screen(nm, mouse_pos)
                                        if node:
                                            nm.set_active_node(node.node_id)
                                            self._start_node_drag(mouse_pos, node)
                                            return True
                                        nm.set_active_node(None)

                                self.begin_rubber_band(self.hover_cell, mouse_pos)
                        else:
                            self.clear_selection()
                    else:
                        self.clear_selection()
                    return True

                if self.editor.tool_manager.is_active(ToolKind.ERASER):
                    if is_hovering:
                        self.editor.tilemap.capture_history("Erase Tile")
                        self.remove_tile()
                    return True

                if self.editor.tool_manager.is_active(ToolKind.FILL):
                    if is_hovering and self.hover_cell:
                        self.flood_fill_at_hover()
                    return True

                if self.editor.tool_manager.is_active(ToolKind.PICK):
                    if is_hovering and self.hover_cell:
                        self.pick_tile_at(self.hover_cell)
                    return True

                if self.editor.tool_manager.is_active(ToolKind.RECT_FILL):
                    if is_hovering and self.hover_cell:
                        self.rect_fill_start = self.hover_cell
                        x, y = self.hover_cell
                        self.rect_fill_rect = (x, y, x, y)
                    return True

                if self.editor.tool_manager.is_active(ToolKind.LINE):
                    if is_hovering and self.hover_cell:
                        self.line_start = self.hover_cell
                        self.line_end = self.hover_cell
                    return True

                if is_hovering and not self.is_panning:
                    if getattr(self.editor, "brush_mode", "tileset") == "alias":
                        self.editor.tilemap.capture_history("Paint Alias")
                    else:
                        self.editor.tilemap.capture_history("Place Tile")
                    self.place_tile()
                    return True

            if event.button == 3:
                if is_hovering and self.hover_cell and not self._open_object_properties_if_hit(mouse_pos):
                    self.pick_tile_at(self.hover_cell)
                return True

        elif event.type == pygame.MOUSEBUTTONUP:
            if self._is_pan_event(event):
                self.is_panning = False
                return True

            if event.button == 1:
                if self._node_drag_state is not None:
                    self._clear_node_drag()
                    return True
                if self.rect_fill_start is not None:
                    self._commit_rect_fill()
                    return True
                if self.line_start is not None:
                    self._commit_line()
                    return True
                if self.is_selecting:
                    self.is_selecting = False
                    dragged = self._rubber_moved
                    self._rubber_moved = False
                    self.selection_start = None
                    if dragged:
                        self._finalize_selection()
                    return True
                if self.is_moving:
                    self.commit_move()
                    return True

        elif event.type == pygame.MOUSEMOTION:
            if self.is_panning:
                dx = (mouse_pos[0] - self.pan_start_pos[0]) / self.zoom_level
                dy = (mouse_pos[1] - self.pan_start_pos[1]) / self.zoom_level

                self.scroll_x = self.pan_start_scroll[0] - dx
                self.scroll_y = self.pan_start_scroll[1] - dy
                return True

            if self._node_drag_state is not None and is_hovering:
                if self._update_node_drag(mouse_pos):
                    return True

            if is_hovering:
                self.hover_cell = self.get_grid_pos(mouse_pos)
            else:
                self.hover_cell = None

            if self.is_selecting and self.selection_start and self.hover_cell:
                if not self._rubber_moved:
                    sx, sy = self._rubber_start_px
                    if abs(mouse_pos[0] - sx) > 4 or abs(mouse_pos[1] - sy) > 4:
                        self._rubber_moved = True
            if self.is_selecting and self._rubber_moved and self.selection_start and self.hover_cell:
                x1 = min(self.selection_start[0], self.hover_cell[0])
                y1 = min(self.selection_start[1], self.hover_cell[1])
                x2 = max(self.selection_start[0], self.hover_cell[0])
                y2 = max(self.selection_start[1], self.hover_cell[1])
                self.selection_rect = (x1, y1, x2, y2)

            if getattr(self, "rect_fill_start", None) and self.hover_cell:
                x1 = min(self.rect_fill_start[0], self.hover_cell[0])
                y1 = min(self.rect_fill_start[1], self.hover_cell[1])
                x2 = max(self.rect_fill_start[0], self.hover_cell[0])
                y2 = max(self.rect_fill_start[1], self.hover_cell[1])
                self.rect_fill_rect = (x1, y1, x2, y2)

            if getattr(self, "line_start", None) and self.hover_cell:
                self.line_end = self.hover_cell

            if self.is_moving and self.move_start_mouse:
                self._update_move_delta(mouse_pos)

        elif event.type == pygame.MOUSEWHEEL:
            if is_hovering:
                mods = pygame.key.get_mods()
                ctrl_held = mods & (pygame.KMOD_LCTRL | pygame.KMOD_RCTRL)
                meta_held = mods & (pygame.KMOD_LMETA | pygame.KMOD_RMETA)
                shift_held = mods & (pygame.KMOD_LSHIFT | pygame.KMOD_RSHIFT)
                if ctrl_held or meta_held:
                    self.zoom_by(event.y * 0.1, pygame.mouse.get_pos())
                elif shift_held:
                    scroll_val = event.y if event.y != 0 else event.x
                    self.scroll_x -= scroll_val * self.scroll_speed
                else:
                    self.scroll_x -= event.x * self.scroll_speed
                    self.scroll_y -= event.y * self.scroll_speed
                self.clamp_scroll()
                self._update_scrollbar_ranges()
                return True

        buttons = pygame.mouse.get_pressed()
        if (
            (
                not self.editor.tool_manager.is_active(ToolKind.PAN)
                and not self.editor.tool_manager.is_active(ToolKind.SELECT)
                and not self.editor.tool_manager.is_active(ToolKind.FILL)
                and not self.editor.tool_manager.is_active(ToolKind.PICK)
                and not self.editor.tool_manager.is_active(ToolKind.RECT_FILL)
                and not self.editor.tool_manager.is_active(ToolKind.LINE)
                and not self.is_panning
            )
            and buttons[0]
            and is_hovering
        ):
            if self.editor.tool_manager.is_active(ToolKind.ERASER):
                self.remove_tile()
            else:
                self.place_tile()
            return True

        return False

    def _tileset_map(self) -> dict:

        ts_widget = getattr(self.editor, "tileset_widget", None)
        if ts_widget is None:
            return {}
        return getattr(ts_widget, "tileset_map", {})

    def _autotile_props(self) -> dict:
        from layers import build_variant_props_lookup

        return build_variant_props_lookup(self._tileset_map())

    def get_selected_brush(self):
        ts_widget = self.editor.tileset_widget
        if not ts_widget or ts_widget.active_idx == -1 or not ts_widget.selected_tile:
            return None, None, None

        tileset_index = ts_widget.active_idx

        if tileset_index < 0 or tileset_index >= len(ts_widget.tilesets):
            return None, None, None

        tileset_data = ts_widget.tilesets[tileset_index]
        tile_rect = ts_widget.selected_tile
        return tileset_index, tileset_data, tile_rect

    def _active_alias(self):
        """(tileset_index, tileset_data, pattern) when alias brush is armed."""
        if getattr(self.editor, "brush_mode", "tileset") != "alias":
            return None
        active = getattr(self.editor, "active_alias", None)
        if not active:
            return None
        _stem, tileset_ref, pattern = active
        ts_widget = getattr(self.editor, "tileset_widget", None)
        if ts_widget is None:
            return None
        from aliases import resolve_tileset

        tilesets = getattr(ts_widget, "tilesets", []) or []
        base = getattr(self.editor, "base_path", None)
        idx = resolve_tileset(tilesets, tileset_ref or "", base=base)
        if idx is None:
            return None
        return idx, tilesets[idx], pattern

    def _place_alias(self, active_layer, tileset_index, tileset_data, pattern) -> int:

        if self.hover_cell is None:
            return 0
        autotile_ok = self.editor.autotile_mode and getattr(self.editor, "autotiler", None)
        vg_map: dict = {}
        selected_group: str | None = None
        if autotile_ok:
            vg_map = self.editor.autotiler.variant_to_group
            groups = getattr(self.editor.autotiler, "groups", [])
            gidx = getattr(self.editor.autotiler, "selected_group_idx", -1)
            if 0 <= gidx < len(groups):
                selected_group = groups[gidx].name
        tm = self.editor.tilemap
        ox, oy = tm.offset
        mw, mh = tm.map_size
        ax, ay = self.hover_cell
        plotted = 0
        flip_h, flip_v = self._brush_flip_flags()
        for dx, dy, variant_id in pattern.cells:
            map_x, map_y = ax + dx, ay + dy
            if not (ox <= map_x < ox + mw and oy <= map_y < oy + mh):
                continue
            tile_data: TypeTile = {
                "pos": (map_x, map_y),
                "ttype": tileset_index,
                "variant": variant_id,
                "flip_h": flip_h,
                "flip_v": flip_v,
            }
            if tileset_data.tile_properties.get(variant_id):
                tile_data["properties"] = tileset_data.tile_properties[variant_id].copy()
            if autotile_ok:
                owner = vg_map.get((tileset_index, variant_id))
                if selected_group:
                    tile_data["autotile_group"] = selected_group
                elif owner:
                    tile_data["autotile_group"] = owner
            active_layer.set_tile((map_x, map_y), tile_data)
            if autotile_ok:
                rules = self.editor.autotiler.rules
                if rules:
                    active_layer.autotile_at_pos((map_x, map_y), rules, self._autotile_props())
            plotted += 1
        self.invalidate_bounds_cache()
        return plotted

    def place_tile(self):
        if not self.editor.tilemap.initialized:
            return
        if getattr(self.editor, "brush_mode", "tileset") == "alias":
            alias = self._active_alias()
            if not alias:
                self.editor.notifications.notify(
                    "No alias armed (or its tileset is missing) — pick one in the Aliases tab"
                )
                return
            tileset_index, tileset_data, pattern = alias
            active_layer = self.editor.tilemap.layer_manager.get_active_layer()
            if not active_layer or active_layer.layer_type != "tile":
                return
            plotted = self._place_alias(active_layer, tileset_index, tileset_data, pattern)
            if plotted:
                self.editor.notifications.success(f"Alias '{pattern.name}': {plotted} tiles plotted")
            return
        res = self.get_selected_brush()
        if not res:
            return

        tileset_index, tileset_data, src_rect = res
        if tileset_index is None or not tileset_data or not src_rect:
            return

        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        if not active_layer:
            return

        if active_layer.layer_type == "image":
            return

        sheet_width = tileset_data.surface.get_width()
        tile_w, tile_h = self.tile_size
        sheet_cols = sheet_width // tile_w

        if active_layer.layer_type == "object":
            self._place_object_free(
                active_layer,
                tileset_index,
                tileset_data,
                src_rect,
                tile_w,
                tile_h,
                sheet_cols,
                tileset_data.tileset_type,
            )
        else:
            if not self.hover_cell:
                return

            self._warn_object_stamp_cutoff(tileset_data, src_rect)
            self._place_tile_grid(
                active_layer,
                tileset_index,
                tileset_data,
                src_rect,
                tile_w,
                tile_h,
                sheet_cols,
            )

        self.invalidate_bounds_cache()

    def _dice_pool(self, src_rect, tile_w: int, tile_h: int, sheet_cols: int) -> list[int] | None:
        """Variant pool for the dice brush, or None when dice is inactive.

        Active only when dice is toggled on and the selection holds more
        than one tile; single-tile selections paint positionally.
        """
        if not getattr(self.editor, "dice_brush", False):
            return None
        sel_w = src_rect[2] // tile_w
        sel_h = src_rect[3] // tile_h
        if sel_w * sel_h <= 1:
            return None
        start_sx = src_rect[0] // tile_w
        start_sy = src_rect[1] // tile_h
        return [(start_sy + y) * sheet_cols + start_sx + x for y in range(sel_h) for x in range(sel_w)]

    @staticmethod
    def _tile_flip_flags(tile: dict) -> tuple[bool, bool]:

        return (bool(tile.get("flip_h")), bool(tile.get("flip_v")))

    def _brush_flip_flags(self) -> tuple[bool, bool]:
        return (
            getattr(self, "brush_flip_h", False),
            getattr(self, "brush_flip_v", False),
        )

    def _notify(self, message: str) -> None:
        notifications = getattr(self.editor, "notifications", None)
        if notifications is not None:
            try:
                notifications.notify(message)
            except Exception:
                pass

    def toggle_brush_flip(self, axis: str) -> None:
        
        if getattr(self, "selection_rect", None):
            if self._flip_selected_tiles(axis):
                return
            return
        if axis == "h":
            state = not getattr(self, "brush_flip_h", False)
            self.brush_flip_h = state
        else:
            state = not getattr(self, "brush_flip_v", False)
            self.brush_flip_v = state
        label = "Flip H" if axis == "h" else "Flip V"
        key = "H" if axis == "h" else "V"
        self._notify(f"{label} brush: {'on' if state else 'off'} (Shift+{key})")

    def _selection_cells(self) -> list[tuple[int, int]]:
        if not self.selection_rect:
            return []
        x1, y1, x2, y2 = self.selection_rect
        return [(gx, gy) for gy in range(y1, y2 + 1) for gx in range(x1, x2 + 1)]

    def _flip_selected_tiles(self, axis: str) -> bool:
        """Mirror selection in place."""
        if not getattr(self, "selection_rect", None):
            return False
        manager = self.editor.tilemap.layer_manager
        active_layer = manager.get_active_layer() if manager else None
        if active_layer is None or active_layer.layer_type != "tile":
            self._notify("Flip needs an active tile layer")
            return False
        if getattr(active_layer, "locked", False):
            self._notify("Layer is locked")
            return False
        key = "flip_h" if axis == "h" else "flip_v"
        cells = self._selection_cells()
        if not cells:
            return False
        cols = sorted({c for c, _ in cells})
        rows = sorted({r for _, r in cells})
        c0, c1 = cols[0], cols[-1]
        r0, r1 = rows[0], rows[-1]
        self.editor.tilemap.capture_history(f"Flip {'H' if axis == 'h' else 'V'} Selection")
        snapshot = {pos: dict(tile) for pos in cells if (tile := active_layer.tiles.get(pos)) is not None}
        for pos in snapshot:
            active_layer.remove_tile(pos)
        flipped = 0
        for (c, r), tile in snapshot.items():
            nc = c0 + c1 - c if axis == "h" else c
            nr = r0 + r1 - r if axis == "v" else r
            tile[key] = not bool(tile.get(key))
            tile["pos"] = (nc, nr)
            active_layer.set_tile((nc, nr), tile)
            flipped += 1
        self.invalidate_bounds_cache()
        self._notify(f"Flipped {flipped} tile(s)")
        return True

    def _warn_object_stamp_cutoff(self, tileset_data, src_rect) -> None:
        
        if getattr(tileset_data, "tileset_type", None) != "object":
            return
        tile_w, tile_h = self.tile_size
        if src_rect[2] <= tile_w and src_rect[3] <= tile_h:
            return
        self._notify(
            f"Sprite {src_rect[2]}x{src_rect[3]} px plotted cut off "
            f"on a {tile_w}px grid; use an object layer for the full sprite"
        )

    def _place_tile_grid(
        self,
        active_layer,
        tileset_index: int,
        tileset_data,
        src_rect: tuple[int, int, int, int],
        tile_w: int,
        tile_h: int,
        sheet_cols: int,
    ):

        if self.hover_cell is None:
            return

        sel_w_tiles = src_rect[2] // tile_w
        sel_h_tiles = src_rect[3] // tile_h

        start_sx = src_rect[0] // tile_w
        start_sy = src_rect[1] // tile_h

        autotile_ok = self.editor.autotile_mode and getattr(self.editor, "autotiler", None)
        vg_map: dict = {}
        selected_group: str | None = None
        if autotile_ok:
            vg_map = self.editor.autotiler.variant_to_group
            groups = getattr(self.editor.autotiler, "groups", [])
            gidx = getattr(self.editor.autotiler, "selected_group_idx", -1)
            if 0 <= gidx < len(groups):
                selected_group = groups[gidx].name

        reassigned: dict[str, int] = {}

        dice_pool = self._dice_pool(src_rect, tile_w, tile_h, sheet_cols)
        paint_w, paint_h = (1, 1) if dice_pool is not None else (sel_w_tiles, sel_h_tiles)
        flip_h, flip_v = self._brush_flip_flags()
        for y_off in range(paint_h):
            for x_off in range(paint_w):
                curr_sx = start_sx + x_off
                curr_sy = start_sy + y_off
                if dice_pool is not None:
                    variant_id = random.choice(dice_pool)
                else:
                    variant_id = (curr_sy * sheet_cols) + curr_sx

                map_x = self.hover_cell[0] + x_off
                map_y = self.hover_cell[1] + y_off
                target_pos = (map_x, map_y)

                tm = self.editor.tilemap
                ox, oy = tm.offset
                mw, mh = tm.map_size
                if not (ox <= map_x < ox + mw and oy <= map_y < oy + mh):
                    continue

                tile_data: TypeTile = {
                    "pos": target_pos,
                    "ttype": (tileset_index),
                    "variant": variant_id,
                    "flip_h": flip_h,
                    "flip_v": flip_v,
                }

                if tileset_data.tile_properties.get(variant_id):
                    tile_data["properties"] = tileset_data.tile_properties[variant_id].copy()

                if autotile_ok:
                    owner = vg_map.get((tileset_index, variant_id))
                    if selected_group:
                        tile_data["autotile_group"] = selected_group
                        if owner and owner != selected_group:
                            reassigned[owner] = reassigned.get(owner, 0) + 1
                    elif owner:
                        tile_data["autotile_group"] = owner

                active_layer.set_tile(target_pos, tile_data)

                if autotile_ok:
                    rules = self.editor.autotiler.rules
                    if rules:
                        active_layer.autotile_at_pos(target_pos, rules, self._autotile_props())

        if autotile_ok and reassigned:
            total = sum(reassigned.values())
            detail = ", ".join(f"{n} from '{o}'" for o, n in sorted(reassigned.items()))
            notifications = getattr(self.editor, "notifications", None)
            if notifications is not None:
                try:
                    notifications.notify(f"Reassigned {total} tile(s) to '{selected_group}' ({detail})")
                except Exception:
                    pass

    def _fill_rect_objects(
        self, active_layer, tileset_index, tileset_data, src_rect, rect
    ) -> None:
        """Stamp one object per grid cell in the rect."""
        tile_w, tile_h = self.tile_size
        sheet_cols = tileset_data.surface.get_width() // tile_w
        sel_w = max(1, src_rect[2] // tile_w)
        sel_h = max(1, src_rect[3] // tile_h)
        start_sx = src_rect[0] // tile_w
        start_sy = src_rect[1] // tile_h
        dice_pool = self._dice_pool(src_rect, tile_w, tile_h, sheet_cols)
        tm = self.editor.tilemap
        ox, oy = tm.offset
        mw, mh = tm.map_size
        rs = getattr(tm, 'render_scale', 1) or 1
        eff_w, eff_h = tile_w * rs, tile_h * rs
        x1, y1, x2, y2 = rect
        self.editor.tilemap.capture_history("Rect Fill")
        filled = 0
        for map_y in range(y1, y2 + 1):
            for map_x in range(x1, x2 + 1):
                if not (ox <= map_x < ox + mw and oy <= map_y < oy + mh):
                    continue
                if filled >= 5000:
                    self.editor.notifications.notify("Rect fill stopped at 5000 objects")
                    self.invalidate_bounds_cache()
                    return
                if dice_pool is not None:
                    variant_id = random.choice(dice_pool)
                else:
                    bx = (map_x - x1) % sel_w
                    by = (map_y - y1) % sel_h
                    variant_id = (start_sy + by) * sheet_cols + (start_sx + bx)
                w, h, variant_id, tileset_type = self._object_spec_for_brush(
                    tileset_index, tileset_data, src_rect, tile_w, tile_h,
                    sheet_cols, cell_variant=variant_id, unit=True,
                )
                obj_data: TypeObject = {
                    "area": {
                        "x": int(map_x * eff_w / rs) if rs else int(map_x * eff_w),
                        "y": int(map_y * eff_h / rs) if rs else int(map_y * eff_h),
                        "w": w,
                        "h": h,
                    },
                    "ttype": int(tileset_index),
                    "tileset_type": tileset_type,
                    "variant": variant_id,
                }
                active_layer.add_object((map_x, map_y), obj_data)
                filled += 1
        self.invalidate_bounds_cache()
        if filled:
            self.editor.notifications.success(f"Rect Fill: {filled} objects placed")

    def _paint_line_objects(
        self, active_layer, tileset_index, tileset_data, src_rect, cells
    ) -> None:
        """Stamp one object per Bresenham cell along the line."""
        tile_w, tile_h = self.tile_size
        sheet_cols = tileset_data.surface.get_width() // tile_w
        start_sx = src_rect[0] // tile_w
        start_sy = src_rect[1] // tile_h
        sel_w = max(1, src_rect[2] // tile_w)
        sel_h = max(1, src_rect[3] // tile_h)
        brush_vids = [
            (start_sy + y) * sheet_cols + (start_sx + x)
            for y in range(sel_h)
            for x in range(sel_w)
        ]
        dice_pool = self._dice_pool(src_rect, tile_w, tile_h, sheet_cols)
        tm = self.editor.tilemap
        ox, oy = tm.offset
        mw, mh = tm.map_size
        rs = getattr(tm, 'render_scale', 1) or 1
        eff_w, eff_h = tile_w * rs, tile_h * rs
        self.editor.tilemap.capture_history("Line")
        painted = 0
        for i, (map_x, map_y) in enumerate(cells):
            if not (ox <= map_x < ox + mw and oy <= map_y < oy + mh):
                continue
            if painted >= 5000:
                self.editor.notifications.notify("Line stopped at 5000 objects")
                self.invalidate_bounds_cache()
                return
            if dice_pool is not None:
                variant_id = random.choice(dice_pool)
            else:
                variant_id = brush_vids[i % len(brush_vids)]
            w, h, variant_id, tileset_type = self._object_spec_for_brush(
                tileset_index, tileset_data, src_rect, tile_w, tile_h,
                sheet_cols, cell_variant=variant_id, unit=True,
            )
            obj_data: TypeObject = {
                "area": {
                    "x": int(map_x * eff_w / rs) if rs else int(map_x * eff_w),
                    "y": int(map_y * eff_h / rs) if rs else int(map_y * eff_h),
                    "w": w,
                    "h": h,
                },
                "ttype": int(tileset_index),
                "tileset_type": tileset_type,
                "variant": variant_id,
            }
            active_layer.add_object((map_x, map_y), obj_data)
            painted += 1
        self.invalidate_bounds_cache()
        if painted:
            self.editor.notifications.success(f"Line: {painted} objects placed")

    def _commit_rect_fill(self):

        start, rect = self.rect_fill_start, self.rect_fill_rect
        self.rect_fill_start = None
        self.rect_fill_rect = None
        if start is None or rect is None:
            return
        if getattr(self.editor, "brush_mode", "tileset") == "alias":
            self.editor.notifications.notify("Alias paints a single plot — switch to Tileset brush for rect fill")
            return
        res = self.get_selected_brush()
        if not res:
            return
        tileset_index, tileset_data, src_rect = res
        if tileset_index is None or not tileset_data or not src_rect:
            return
        manager = self.editor.tilemap.layer_manager
        active_layer = manager.get_active_layer() if manager else None
        if active_layer is None or active_layer.layer_type not in ("tile", "object"):
            return
        if active_layer.layer_type == "object":
            self._fill_rect_objects(active_layer, tileset_index, tileset_data, src_rect, rect)
            return

        tile_w, tile_h = self.tile_size
        sheet_cols = tileset_data.surface.get_width() // tile_w
        sel_w = max(1, src_rect[2] // tile_w)
        sel_h = max(1, src_rect[3] // tile_h)
        start_sx = src_rect[0] // tile_w
        start_sy = src_rect[1] // tile_h
        dice_pool = self._dice_pool(src_rect, tile_w, tile_h, sheet_cols)

        autotile_ok = self.editor.autotile_mode and getattr(self.editor, "autotiler", None)
        selected_group = None
        vg_map: dict = {}
        if autotile_ok:
            groups = getattr(self.editor.autotiler, "groups", [])
            gidx = getattr(self.editor.autotiler, "selected_group_idx", -1)
            if 0 <= gidx < len(groups):
                selected_group = groups[gidx].name
            vg_map = getattr(self.editor.autotiler, "variant_to_group", {})

        tm = self.editor.tilemap
        ox, oy = tm.offset
        mw, mh = tm.map_size
        x1, y1, x2, y2 = rect
        filled = 0
        flip_h, flip_v = self._brush_flip_flags()
        self.editor.tilemap.capture_history("Rect Fill")
        for map_y in range(y1, y2 + 1):
            for map_x in range(x1, x2 + 1):
                if not (ox <= map_x < ox + mw and oy <= map_y < oy + mh):
                    continue
                if dice_pool is not None:
                    variant_id = random.choice(dice_pool)
                else:
                    bx = (map_x - x1) % sel_w
                    by = (map_y - y1) % sel_h
                    variant_id = (start_sy + by) * sheet_cols + (start_sx + bx)
                tile_data: TypeTile = {
                    "pos": (map_x, map_y),
                    "ttype": tileset_index,
                    "variant": variant_id,
                    "flip_h": flip_h,
                    "flip_v": flip_v,
                }
                if tileset_data.tile_properties.get(variant_id):
                    tile_data["properties"] = tileset_data.tile_properties[variant_id].copy()
                if selected_group:
                    tile_data["autotile_group"] = selected_group
                elif autotile_ok:
                    owner = vg_map.get((tileset_index, variant_id))
                    if owner:
                        tile_data["autotile_group"] = owner
                active_layer.set_tile((map_x, map_y), tile_data)
                if autotile_ok:
                    rules = self.editor.autotiler.rules
                    if rules:
                        active_layer.autotile_at_pos((map_x, map_y), rules, self._autotile_props())
                filled += 1
        self.invalidate_bounds_cache()
        if filled:
            self.editor.notifications.success(f"Rect Fill: {filled} tiles filled")

    @staticmethod
    def bresenham_line(x0: int, y0: int, x1: int, y1: int) -> list[tuple[int, int]]:

        cells = []
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        x, y = x0, y0
        while True:
            cells.append((x, y))
            if x == x1 and y == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x += sx
            if e2 <= dx:
                err += dx
                y += sy
        return cells

    def _commit_line(self):

        start, end = self.line_start, self.line_end
        self.line_start = None
        self.line_end = None
        if start is None or end is None:
            return
        if getattr(self.editor, "brush_mode", "tileset") == "alias":
            self.editor.notifications.notify("Alias paints a single plot — switch to Tileset brush for lines")
            return
        res = self.get_selected_brush()
        if not res:
            return
        tileset_index, tileset_data, src_rect = res
        if tileset_index is None or not tileset_data or not src_rect:
            return
        manager = self.editor.tilemap.layer_manager
        active_layer = manager.get_active_layer() if manager else None
        if active_layer is None or active_layer.layer_type not in ("tile", "object"):
            return
        if active_layer.layer_type == "object":
            cells = self.bresenham_line(start[0], start[1], end[0], end[1])
            self._paint_line_objects(active_layer, tileset_index, tileset_data, src_rect, cells)
            return

        tile_w, tile_h = self.tile_size
        sheet_cols = tileset_data.surface.get_width() // tile_w
        sel_w = max(1, src_rect[2] // tile_w)
        sel_h = max(1, src_rect[3] // tile_h)
        brush_vids = [
            (src_rect[1] // tile_h + y) * sheet_cols + (src_rect[0] // tile_w + x)
            for y in range(sel_h)
            for x in range(sel_w)
        ]
        dice_pool = self._dice_pool(src_rect, tile_w, tile_h, sheet_cols)

        autotile_ok = self.editor.autotile_mode and getattr(self.editor, "autotiler", None)
        selected_group = None
        vg_map: dict = {}
        if autotile_ok:
            groups = getattr(self.editor.autotiler, "groups", [])
            gidx = getattr(self.editor.autotiler, "selected_group_idx", -1)
            if 0 <= gidx < len(groups):
                selected_group = groups[gidx].name
            vg_map = getattr(self.editor.autotiler, "variant_to_group", {})

        tm = self.editor.tilemap
        ox, oy = tm.offset
        mw, mh = tm.map_size
        cells = self.bresenham_line(start[0], start[1], end[0], end[1])
        painted = 0
        flip_h, flip_v = self._brush_flip_flags()
        self.editor.tilemap.capture_history("Line")
        for i, (map_x, map_y) in enumerate(cells):
            if not (ox <= map_x < ox + mw and oy <= map_y < oy + mh):
                continue
            if dice_pool is not None:
                variant_id = random.choice(dice_pool)
            else:
                variant_id = brush_vids[i % len(brush_vids)]
            tile_data: TypeTile = {
                "pos": (map_x, map_y),
                "ttype": tileset_index,
                "variant": variant_id,
                "flip_h": flip_h,
                "flip_v": flip_v,
            }
            if tileset_data.tile_properties.get(variant_id):
                tile_data["properties"] = tileset_data.tile_properties[variant_id].copy()
            if selected_group:
                tile_data["autotile_group"] = selected_group
            elif autotile_ok:
                owner = vg_map.get((tileset_index, variant_id))
                if owner:
                    tile_data["autotile_group"] = owner
            active_layer.set_tile((map_x, map_y), tile_data)
            if autotile_ok:
                rules = self.editor.autotiler.rules
                if rules:
                    active_layer.autotile_at_pos((map_x, map_y), rules, self._autotile_props())
            painted += 1
        self.invalidate_bounds_cache()
        if painted:
            self.editor.notifications.success(f"Line: {painted} tiles painted")

    def replace_variant(self) -> int:
        """Swap the last-picked variant for the brush variant, layer-wide.

        Source = last `I`-picked tile; target = brush top-left. Same
        tileset only, active tile layer only, one history entry. Group
        stamps follow paint rules (selected group wins, else the new
        variant's owner, else the tile keeps its group).
        """
        src = getattr(self.editor, "last_picked", None)
        if src is None:
            self.editor.notifications.notify("Pick a source tile first (I)")
            return 0
        res = self.get_selected_brush()
        if not res:
            self.editor.notifications.notify("Select a replacement tile")
            return 0
        tileset_index, tileset_data, src_rect = res
        if tileset_index is None or not tileset_data or not src_rect:
            self.editor.notifications.notify("Select a replacement tile")
            return 0
        tile_w, tile_h = self.tile_size
        sheet_cols = tileset_data.surface.get_width() // tile_w
        new_variant = (src_rect[1] // tile_h) * sheet_cols + (src_rect[0] // tile_w)
        if int(tileset_index) != int(src[0]):
            self.editor.notifications.notify("Replace needs one tileset (pick + brush)")
            return 0
        if int(new_variant) == int(src[1]):
            self.editor.notifications.notify("Source and replacement match")
            return 0
        manager = self.editor.tilemap.layer_manager
        active_layer = manager.get_active_layer() if manager else None
        if active_layer is None or active_layer.layer_type != "tile":
            self.editor.notifications.notify("Replace needs an active tile layer")
            return 0

        autotiler = getattr(self.editor, "autotiler", None)
        groups = getattr(autotiler, "groups", []) if autotiler else []
        gidx = getattr(autotiler, "selected_group_idx", -1) if autotiler else -1
        selected_group = groups[gidx].name if 0 <= gidx < len(groups) else None
        vg_map = getattr(autotiler, "variant_to_group", {}) if autotiler else {}

        self.editor.tilemap.capture_history("Replace Variant")
        swapped = 0
        reassigned: dict[str, int] = {}
        for pos, tile in list(active_layer.tiles.items()):
            if int(tile["ttype"]) != int(src[0]) or int(tile["variant"]) != int(src[1]):
                continue
            new_tile = dict(tile)
            new_tile["variant"] = int(new_variant)
            if variant_props := tileset_data.tile_properties.get(int(new_variant)):
                new_tile["properties"] = dict(variant_props)
            elif "properties" in new_tile:
                del new_tile["properties"]
            owner = vg_map.get((int(tileset_index), int(new_variant)))
            if selected_group:
                if tile.get("autotile_group") != selected_group:
                    reassigned[tile.get("autotile_group") or "legacy"] = (
                        reassigned.get(tile.get("autotile_group") or "legacy", 0) + 1
                    )
                new_tile["autotile_group"] = selected_group
            elif owner:
                new_tile["autotile_group"] = owner
            active_layer.set_tile(pos, new_tile)
            swapped += 1
        self.invalidate_bounds_cache()
        if swapped:
            detail = ""
            if selected_group and reassigned:
                detail = ", ".join(f"{n} from '{o}'" for o, n in sorted(reassigned.items()))
                detail = f" ({detail})"
            self.editor.notifications.success(f"Replace: {swapped} tiles {src[1]} -> {new_variant}{detail}")
        else:
            self.editor.notifications.notify("Replace: no matching tiles on layer")
        return swapped

    def _object_spec_for_brush(
        self,
        tileset_index: int,
        tileset_data,
        src_rect: tuple[int, int, int, int],
        tile_w: int,
        tile_h: int,
        sheet_cols: int,
        cell_variant: int | None = None,
        unit: bool = False,
    ) -> tuple[int, int, int, str]:
        """(w, h, variant, tileset_type) for stamping one object from the brush.

        unit=False keeps the whole selection as one entity (free placement);
        unit=True stamps a single tile cell (rect/line fill).
        """
        tileset_type = getattr(tileset_data, "tileset_type", "tile") or "tile"
        if tileset_type == "object":
            animation = getattr(tileset_data, "animation", None) or {}
            if animation and "frame_w" in animation and "frame_h" in animation:
                sel_width = animation["frame_w"]
                sel_height = animation["frame_h"]
            elif (
                animation
                and animation.get("frame_count", 1) > 1
                and tileset_data.surface.get_width() % animation["frame_count"] == 0
            ):
                fc = animation["frame_count"]
                sel_width = tileset_data.surface.get_width() // fc
                sel_height = tileset_data.surface.get_height()
            else:
                sel_width = tileset_data.surface.get_width()
                sel_height = tileset_data.surface.get_height()
            return (sel_width, sel_height, 0, tileset_type)
        if cell_variant is None:
            start_sx = src_rect[0] // tile_w
            start_sy = src_rect[1] // tile_h
            cell_variant = (start_sy * sheet_cols) + start_sx
        if unit:
            return (tile_w, tile_h, cell_variant, tileset_type)
        return (src_rect[2], src_rect[3], cell_variant, tileset_type)

    def _place_object_free(
        self,
        active_layer,
        tileset_index: int,
        tileset_data,
        src_rect: tuple[int, int, int, int],
        tile_w: int,
        tile_h: int,
        sheet_cols: int,
        tileset_type: str = "object",
    ):
        """Place objects at exact pixel position (free placement).

        For object layers, place the ENTIRE selection as a single entity
        at the exact mouse position, NOT sliced into individual tiles.
        Works with both object and tile tilesets.
        """
        mouse_pos = pygame.mouse.get_pos()
        world_pos = self.screen_to_world(mouse_pos)
        rs = self.editor.tilemap.render_scale

        sel_width, sel_height, variant_id, tileset_type = self._object_spec_for_brush(
            tileset_index, tileset_data, src_rect, tile_w, tile_h, sheet_cols
        )

        obj_data: TypeObject = {
            "area": {
                "x": int(world_pos[0] / rs) if rs else world_pos[0],
                "y": int(world_pos[1] / rs) if rs else world_pos[1],
                "w": sel_width,
                "h": sel_height,
            },
            "ttype": int(tileset_index),
            "tileset_type": tileset_type,
            "variant": variant_id,
        }

        active_layer.add_object((world_pos[0], world_pos[1]), obj_data)

    def flood_fill_at_hover(self) -> bool:
        """Flood fill at the hover cell with the selected brush.

        Shared by the F key and the Fill tool. Returns True if a fill ran.
        """
        if not self.hover_cell:
            return False
        res = self.get_selected_brush()
        if not res:
            return False
        tileset_index, tileset_data, src_rect = res
        if tileset_index is None or not tileset_data or not src_rect:
            return False
        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        if not active_layer or active_layer.layer_type != "tile":
            return False
        self.editor.tilemap.capture_history("Flood Fill")
        tile_w, tile_h = self.tile_size
        sheet_cols = tileset_data.surface.get_width() // tile_w
        variant_id = (src_rect[1] // tile_h * sheet_cols) + (src_rect[0] // tile_w)

        flip_h, flip_v = self._brush_flip_flags()
        new_data: TypeTile = {
            "ttype": tileset_index,
            "variant": variant_id,
            "pos": (0, 0),
            "flip_h": flip_h,
            "flip_v": flip_v,
        }
        if self.editor.autotile_mode and getattr(self.editor, "autotiler", None):
            autotiler = self.editor.autotiler
            stamp: str | None = None
            groups = getattr(autotiler, "groups", [])
            gidx = getattr(autotiler, "selected_group_idx", -1)
            if 0 <= gidx < len(groups):
                stamp = groups[gidx].name
            if stamp is None:
                try:
                    stamp = autotiler.variant_to_group.get((tileset_index, variant_id))
                except Exception:
                    stamp = None
            if stamp:
                new_data["autotile_group"] = stamp
        active_layer.flood_fill(
            self.hover_cell,
            new_data,
            self.editor.tilemap.map_size,
            offset=self.editor.tilemap.offset,
        )
        return True

    def remove_tile(self):
        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        if not active_layer:
            return

        if active_layer.layer_type == "image":
            return

        if active_layer.layer_type == "object":
            mouse_pos = pygame.mouse.get_pos()
            world_pos = self.screen_to_world(mouse_pos)
            rs = self.editor.tilemap.render_scale

            tile_w, tile_h = self.tile_size
            erase_w = tile_w * self.eraser_size
            erase_h = tile_h * self.eraser_size
            erase_rect = Rect(
                int(world_pos[0] / rs) - erase_w // 2 if rs else world_pos[0] - erase_w // 2,
                int(world_pos[1] / rs) - erase_h // 2 if rs else world_pos[1] - erase_h // 2,
                erase_w,
                erase_h,
            )

            for obj_id, obj in list(active_layer.get_all_objects().items()):
                area = obj["area"]
                obj_rect = Rect(area["x"], area["y"], area["w"], area["h"])

                if erase_rect.colliderect(obj_rect):
                    active_layer.remove_object(obj_id)
            self.invalidate_bounds_cache()
        else:
            if not self.hover_cell:
                return

            for dy in range(self.eraser_size):
                for dx in range(self.eraser_size):
                    pos = (self.hover_cell[0] + dx, self.hover_cell[1] + dy)
                    active_layer.remove_tile(pos)

                    if self.editor.autotile_mode and getattr(self.editor, "autotiler", None):
                        rules = self.editor.autotiler.rules
                        if rules:
                            active_layer.autotile_at_pos(pos, rules, self._autotile_props())

            self.invalidate_bounds_cache()

    def pick_tile_at(self, grid_pos: tuple[int, int]):
        """Pick/eye-drop a tile from the map at the given grid position.

        Switches to the tile's tileset tab and selects the tile in the
        tileset panel.
        """
        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        if not active_layer:
            return

        ts_widget = self.editor.tileset_widget
        if not ts_widget:
            return

        if active_layer.layer_type == "tile":
            tile = active_layer.get_tile(grid_pos)
            if not tile:
                return
            ttype = int(tile["ttype"])
            variant = tile["variant"]
            ts_widget.select_tile_by_variant(ttype, variant)
            self.editor.last_picked = (ttype, variant)
        elif active_layer.layer_type == "object":
            mouse_pos = pygame.mouse.get_pos()
            world_pos = self.screen_to_world(mouse_pos)
            rs = self.editor.tilemap.render_scale
            pick_pos = (int(world_pos[0] / rs), int(world_pos[1] / rs)) if rs else world_pos
            for _obj_id, obj in reversed(list(active_layer.get_all_objects().items())):
                area = obj["area"]
                obj_rect = Rect(area["x"], area["y"], area["w"], area["h"])
                if obj_rect.collidepoint(pick_pos):
                    ttype = int(obj["ttype"])
                    variant = obj["variant"]
                    ts_widget.select_tile_by_variant(ttype, variant)
                    return

    def _open_object_properties_if_hit(self, mouse_pos: tuple[int, int]) -> bool:
        """Open the placed object's own properties under the cursor.

        Returns True when an object was hit (event consumed), False otherwise
        so the caller can fall back to the eyedropper behavior.
        """
        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        if not active_layer or active_layer.layer_type != "object":
            return False

        ts_widget = self.editor.tileset_widget
        if not ts_widget:
            return False

        world_pos = self.screen_to_world(mouse_pos)
        rs = self.editor.tilemap.render_scale
        pick_pos = (int(world_pos[0] / rs), int(world_pos[1] / rs)) if rs else world_pos

        for obj_id, obj in reversed(list(active_layer.get_all_objects().items())):
            area = obj["area"]
            obj_rect = Rect(area["x"], area["y"], area["w"], area["h"])
            if obj_rect.collidepoint(pick_pos):
                ts = ts_widget.get_tileset_by_index(int(obj["ttype"]))
                self.editor.context_dispatch.open(
                    PropertyContext(
                        ContextKind.MAP_OBJECT,
                        obj,
                        {
                            "obj_id": obj_id,
                            "layer_name": active_layer.name,
                            "tileset_name": ts.name if ts else None,
                        },
                    )
                )
                return True
        return False

    def begin_rubber_band(self, cell: tuple[int, int], mouse_px: tuple[int, int]) -> None:

        self.selection_start = cell
        self.is_selecting = True
        self._rubber_moved = False
        self._rubber_start_px = mouse_px

    def clear_selection(self) -> None:

        self.selection_rect = None
        self.selection_start = None
        self.is_selecting = False
        self._rubber_moved = False

    def _point_in_selection(self, grid_pos: tuple[int, int]) -> bool:
        if not self.selection_rect:
            return False
        x1, y1, x2, y2 = self.selection_rect
        return x1 <= grid_pos[0] <= x2 and y1 <= grid_pos[1] <= y2

    def _finalize_selection(self):
        if self.selection_rect:
            x1, y1, x2, y2 = self.selection_rect
            if x1 == x2 and y1 == y2:
                self.selection_rect = None

    def create_alias_from_selection(self) -> bool:
        """Save the selected tile region as an alias in its tileset's file.

        Tile-only: every selected cell must resolve to a single tileset,
        otherwise the request is rejected with a notice. The alias is
        auto-named, persisted immediately, and registered into the active
        palette scope so it is paintable at once (rename later in Composer).
        """
        from aliases import AliasFile, AliasPattern

        notify = self.editor.notifications.notify
        rect = getattr(self, "selection_rect", None)
        if not rect:
            notify("Select a tile region first (Select tool)")
            return False
        manager = self.editor.tilemap.layer_manager
        active_layer = manager.get_active_layer() if manager else None
        if active_layer is None or active_layer.layer_type != "tile":
            notify("Create Alias needs an active tile layer")
            return False
        x1, y1, x2, y2 = rect
        ts_widget = getattr(self.editor, "tileset_widget", None)
        tilesets = getattr(ts_widget, "tilesets", []) or []
        by_tileset: dict[int, list[tuple[int, int, int]]] = {}
        for y in range(y1, y2 + 1):
            for x in range(x1, x2 + 1):
                tile = active_layer.get_tile((x, y))
                if tile is None:
                    continue
                ttype = tile.get("ttype")
                variant = tile.get("variant")
                if not isinstance(ttype, int) or not isinstance(variant, int):
                    continue
                by_tileset.setdefault(ttype, []).append((x - x1, y - y1, variant))
        if not by_tileset:
            notify("Selection is empty — nothing to save")
            return False
        if len(by_tileset) > 1:
            notify("Selection spans multiple tilesets — one alias = one tileset")
            return False
        ttype, cells = next(iter(by_tileset.items()))
        if ttype < 0 or ttype >= len(tilesets):
            notify("Selection tileset is not loaded")
            return False
        ts = tilesets[ttype]
        ts_path = Path(getattr(ts, "path", "") or "")
        if not ts_path.name:
            notify("Selection tileset has no path")
            return False
        try:
            from utils.project_paths import to_project_path

            base = getattr(self.editor, "base_path", None)
            tileset_ref = to_project_path(ts_path, Path(base)) if base else ts_path.name
        except Exception:
            tileset_ref = ts_path.name
        from aliases import alias_key_for, load_alias_path, resolve_alias_path

        aliases_dir = Path(self.editor.data_root) / self.editor.config.get("aliases_path", "aliases")
        key = alias_key_for(tileset_ref)
        path = resolve_alias_path(aliases_dir, tileset_ref)
        existing = load_alias_path(aliases_dir, tileset_ref)
        if existing is not None:
            loaded = AliasFile.load(existing)
            if not loaded.tileset or loaded.tileset == tileset_ref:
                alias_file = loaded
            else:
                alias_file = AliasFile(tileset=tileset_ref)
        else:
            alias_file = AliasFile(tileset=tileset_ref)
        if not alias_file.tileset:
            alias_file.tileset = tileset_ref
        taken = {a.name for a in alias_file.aliases}
        n = len(alias_file.aliases) + 1
        name = f"Alias {n}"
        while name in taken:
            n += 1
            name = f"Alias {n}"
        alias_file.aliases.append(AliasPattern(name=name, w=x2 - x1 + 1, h=y2 - y1 + 1, cells=sorted(cells)))
        try:
            alias_file.save(path)
        except OSError as e:
            notify(f"Could not save alias: {e}")
            return False
        register = getattr(self.editor, "register_alias_source", None)
        if callable(register):
            register(key)
        palette = getattr(self.editor, "alias_palette", None)
        if palette is not None and hasattr(palette, "refresh_items"):
            palette.refresh_items(force=True)
        self.editor.notifications.success(f"Alias '{name}' saved — rename anytime in Composer (F2)")
        return True

    def copy_selection(self):
        if not self.selection_rect:
            return

        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        if not active_layer:
            return

        x1, y1, x2, y2 = self.selection_rect
        self.clipboard = {
            "layer_type": active_layer.layer_type,
            "origin": (x1, y1),
            "tiles": {},
            "objects": [],
        }

        if active_layer.layer_type == "tile":
            for gy in range(y1, y2 + 1):
                for gx in range(x1, x2 + 1):
                    tile = active_layer.get_tile((gx, gy))
                    if tile:
                        rel_pos = (gx - x1, gy - y1)
                        self.clipboard["tiles"][rel_pos] = tile.copy()
        elif active_layer.layer_type == "object":
            tile_w, tile_h = self.tile_size
            sel_rect = Rect(
                x1 * tile_w,
                y1 * tile_h,
                (x2 - x1 + 1) * tile_w,
                (y2 - y1 + 1) * tile_h,
            )
            for _obj_id, obj in active_layer.get_all_objects().items():
                area = obj["area"]
                obj_rect = Rect(area["x"], area["y"], area["w"], area["h"])
                if sel_rect.contains(obj_rect):
                    rel_obj = obj.copy()
                    rel_obj["area"] = {
                        "x": area["x"] - sel_rect.x,
                        "y": area["y"] - sel_rect.y,
                        "w": area["w"],
                        "h": area["h"],
                    }
                    self.clipboard["objects"].append(rel_obj)

        count = len(self.clipboard["tiles"]) + len(self.clipboard["objects"])
        if count > 0:
            self.editor.notifications.success(f"Copied {count} items")
        else:
            self.clipboard = None
            self.editor.notifications.notify("Nothing to copy")

    def paste_clipboard(self, target_pos: tuple[int, int]):
        if not self.clipboard:
            return

        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        if not active_layer:
            return

        self.clipboard["origin"]

        if self.clipboard["layer_type"] == "tile" and active_layer.layer_type == "tile":
            for rel_pos, tile in self.clipboard["tiles"].items():
                gx = target_pos[0] + rel_pos[0]
                gy = target_pos[1] + rel_pos[1]
                new_tile = tile.copy()
                new_tile["pos"] = (gx, gy)
                active_layer.set_tile((gx, gy), new_tile)
            count = len(self.clipboard["tiles"])
            self.editor.notifications.success(f"Pasted {count} tiles")
            self.invalidate_bounds_cache()

        elif self.clipboard["layer_type"] == "object" and active_layer.layer_type == "object":
            tile_w, tile_h = self.tile_size
            target_pixel = (
                target_pos[0] * tile_w,
                target_pos[1] * tile_h,
            )
            for obj in self.clipboard["objects"]:
                new_obj = obj.copy()
                new_obj["area"] = {
                    "x": target_pixel[0] + obj["area"]["x"],
                    "y": target_pixel[1] + obj["area"]["y"],
                    "w": obj["area"]["w"],
                    "h": obj["area"]["h"],
                }
                active_layer.add_object((new_obj["area"]["x"], new_obj["area"]["y"]), new_obj)
            count = len(self.clipboard["objects"])
            self.editor.notifications.success(f"Pasted {count} objects")
            self.invalidate_bounds_cache()
        else:
            self.editor.notifications.notify("Cannot paste: layer type mismatch")

    def delete_selection(self):
        if not self.selection_rect:
            return

        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        if not active_layer:
            return

        x1, y1, x2, y2 = self.selection_rect

        if active_layer.layer_type == "tile":
            count = 0
            for gy in range(y1, y2 + 1):
                for gx in range(x1, x2 + 1):
                    if active_layer.remove_tile((gx, gy)):
                        count += 1
            self.editor.notifications.success(f"Deleted {count} tiles")
        elif active_layer.layer_type == "object":
            tile_w, tile_h = self.tile_size
            sel_rect = Rect(
                x1 * tile_w,
                y1 * tile_h,
                (x2 - x1 + 1) * tile_w,
                (y2 - y1 + 1) * tile_h,
            )
            count = 0
            for obj_id, obj in list(active_layer.get_all_objects().items()):
                area = obj["area"]
                obj_rect = Rect(area["x"], area["y"], area["w"], area["h"])
                if sel_rect.colliderect(obj_rect):
                    active_layer.remove_object(obj_id)
                    count += 1
            self.editor.notifications.success(f"Deleted {count} objects")

        self.clear_selection()
        self.invalidate_bounds_cache()

    def _begin_move(self, mouse_pos: tuple[int, int]):

        self.is_moving = True
        self.move_start_mouse = mouse_pos
        self.move_origin_rect = self.selection_rect
        self.move_delta = (0, 0)

        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        if active_layer and active_layer.layer_type == "object" and self.move_origin_rect:
            self._object_move_origins.clear()
            x1, y1, x2, y2 = self.move_origin_rect
            tile_w, tile_h = self.tile_size
            sel_rect = Rect(
                x1 * tile_w,
                y1 * tile_h,
                (x2 - x1 + 1) * tile_w,
                (y2 - y1 + 1) * tile_h,
            )
            for obj_id, obj in active_layer.get_all_objects().items():
                obj_rect = Rect(
                    obj["area"]["x"],
                    obj["area"]["y"],
                    obj["area"]["w"],
                    obj["area"]["h"],
                )
                if sel_rect.colliderect(obj_rect):
                    self._object_move_origins[obj_id] = {
                        "x": obj["area"]["x"],
                        "y": obj["area"]["y"],
                        "w": obj["area"]["w"],
                        "h": obj["area"]["h"],
                    }

    def _update_move_delta(self, mouse_pos: tuple[int, int]):

        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        if not active_layer or not self.move_origin_rect:
            return

        dx_screen = mouse_pos[0] - self.move_start_mouse[0]
        dy_screen = mouse_pos[1] - self.move_start_mouse[1]

        if active_layer.layer_type == "tile":
            eff_w, eff_h = self.effective_tile_size
            grid_dx = int(dx_screen / (eff_w * self.zoom_level))
            grid_dy = int(dy_screen / (eff_h * self.zoom_level))
            self.move_delta = (grid_dx, grid_dy)
        else:
            world_dx = dx_screen / self.zoom_level
            world_dy = dy_screen / self.zoom_level
            rs = self.editor.tilemap.render_scale
            if rs:
                world_dx = int(world_dx / rs)
                world_dy = int(world_dy / rs)
            else:
                world_dx = int(world_dx)
                world_dy = int(world_dy)
            self.move_delta = (world_dx, world_dy)

            for obj_id, orig in list(self._object_move_origins.items()):
                if obj_id in active_layer.objects:
                    obj = active_layer.objects[obj_id]
                    obj["area"]["x"] = orig["x"] + world_dx
                    obj["area"]["y"] = orig["y"] + world_dy

    def commit_move(self):

        if not self.is_moving or not self.move_origin_rect:
            return

        dx, dy = self.move_delta
        if dx == 0 and dy == 0:
            self.is_moving = False
            self.move_start_mouse = None
            self.move_origin_rect = None
            return

        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        if not active_layer:
            self.is_moving = False
            self.move_start_mouse = None
            self.move_origin_rect = None
            return

        self.editor.tilemap.capture_history("Move Selection")

        x1, y1, x2, y2 = self.move_origin_rect

        if active_layer.layer_type == "tile":
            tiles_to_move = []
            for gy in range(y1, y2 + 1):
                for gx in range(x1, x2 + 1):
                    tile = active_layer.get_tile((gx, gy))
                    if tile:
                        tiles_to_move.append(((gx, gy), tile.copy()))

            for pos, _ in tiles_to_move:
                active_layer.remove_tile(pos)

            for (_, _), tile in tiles_to_move:
                new_pos = (tile["pos"][0] + dx, tile["pos"][1] + dy)
                new_tile = tile.copy()
                new_tile["pos"] = new_pos
                active_layer.set_tile(new_pos, new_tile)

            self.selection_rect = (x1 + dx, y1 + dy, x2 + dx, y2 + dy)
            self._selection_pixel_offset = (0, 0)

        elif active_layer.layer_type == "object":
            self._object_move_origins.clear()
            tile_w, tile_h = self.tile_size
            grid_dx = int(dx // tile_w) if tile_w else 0
            grid_dy = int(dy // tile_h) if tile_h else 0
            self.selection_rect = (
                x1 + grid_dx,
                y1 + grid_dy,
                x2 + grid_dx,
                y2 + grid_dy,
            )
            self._selection_pixel_offset = (
                dx - grid_dx * tile_w,
                dy - grid_dy * tile_h,
            )
        else:
            self._selection_pixel_offset = (0, 0)

        self.is_moving = False
        self.move_start_mouse = None
        self.move_origin_rect = None
        self.move_delta = (0, 0)
        self.invalidate_bounds_cache()

    def cancel_move(self):

        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        if active_layer and active_layer.layer_type == "object" and self._object_move_origins:
            for obj_id, orig in self._object_move_origins.items():
                if obj_id in active_layer.objects:
                    obj = active_layer.objects[obj_id]
                    obj["area"]["x"] = orig["x"]
                    obj["area"]["y"] = orig["y"]
                    obj["area"]["w"] = orig["w"]
                    obj["area"]["h"] = orig["h"]
            self._object_move_origins.clear()

        origin = self.move_origin_rect
        self.is_moving = False
        self.move_start_mouse = None
        self.move_origin_rect = None
        self.move_delta = (0, 0)
        if origin:
            self.selection_rect = origin

    def _draw_background(self, screen):

        try:
            if self.rect.width <= 0 or self.rect.height <= 0:
                return
            eff_w, eff_h = self.effective_tile_size
            map_w, map_h = self.editor.tilemap.map_size
            if eff_w <= 0 or eff_h <= 0 or map_w <= 0 or map_h <= 0:
                pygame.draw.rect(screen, COLORS.panel, self.rect)
                return

            pygame.draw.rect(screen, COLORS.panel_alt, self.rect)

            ox, oy = self.editor.tilemap.offset
            map_rect = self.world_rect_to_screen(ox * eff_w, oy * eff_h, map_w * eff_w, map_h * eff_h)
            if map_rect.w <= 0 or map_rect.h <= 0:
                return

            visible = map_rect.clip(self.rect)
            if visible.width > 0 and visible.height > 0:
                pygame.draw.rect(screen, COLORS.panel, visible)
                pygame.draw.rect(screen, COLORS.accent, visible, 3)
        except Exception:
            pygame.draw.rect(screen, COLORS.panel, self.rect)

    def draw(self, screen: Surface):
        prev_clip = screen.get_clip()
        try:
            tilemap = self.editor.tilemap

            if tilemap.initialized:
                self._draw_background(screen)
            else:
                pygame.draw.rect(screen, COLORS.panel, self.rect)

            widget_clip = self.rect.clip(screen.get_rect())

            screen.set_clip(widget_clip)

            if tilemap.initialized:
                self.render_map(screen)
                if self.show_grid:
                    self._draw_grid(screen)
                if self.show_map_boundary:
                    self._draw_map_boundary(screen)
            else:
                if not hasattr(self, "_last_init_warn") or pygame.time.get_ticks() - self._last_init_warn > 5000:
                    print("DEBUG: Tilemap not initialized, skipping render")
                    self._last_init_warn = pygame.time.get_ticks()

            self._draw_preview(screen)
            self._draw_move_preview(screen)
            self._draw_selection_rect(screen)
            self._draw_active_image_layer_selection(screen)
            self._draw_nodes(screen)

            screen.set_clip(prev_clip)
            self._draw_eraser_overlay(screen)
            self._draw_status_bar(screen)
            if tilemap.initialized:
                self._v_scroll.draw(screen)
                self._h_scroll.draw(screen)
            pygame.draw.rect(screen, COLORS.border, self.rect, 1)
        except Exception:
            import traceback

            traceback.print_exc()
            pygame.draw.rect(screen, COLORS.panel, self.rect)
        finally:
            screen.set_clip(prev_clip)

    def _draw_preview(self, screen):
        active_layer = self.editor.tilemap.layer_manager.get_active_layer()

        if self.editor.tool_manager.is_active(ToolKind.ERASER):
            if active_layer and active_layer.layer_type == "object" and self.rect.collidepoint(pygame.mouse.get_pos()):
                mouse_pos = pygame.mouse.get_pos()
                wx, wy = self.screen_to_world(mouse_pos)
                tile_w, tile_h = self.tile_size
                erase_w = tile_w * self.eraser_size
                erase_h = tile_h * self.eraser_size
                dest_rect = self.world_rect_to_screen(wx - erase_w / 2, wy - erase_h / 2, erase_w, erase_h)
                pygame.draw.rect(screen, COLORS.danger, dest_rect, 2)
                return
            if self.hover_cell:
                c, r = self.hover_cell
                n = self.eraser_size
                dest_rect = self.cell_range_rect(c, r, c + n - 1, r + n - 1)
                pygame.draw.rect(screen, COLORS.danger, dest_rect, 2)
                return

        if self.is_moving and self.hover_cell:
            return

        alias = self._active_alias()
        if alias and self.hover_cell:
            self._draw_alias_preview(screen, active_layer, *alias)
            return

        tool_manager = self.editor.tool_manager
        if tool_manager.is_active(ToolKind.SELECT) or tool_manager.is_active(ToolKind.PAN):
            return
        if tool_manager.is_active(ToolKind.PICK):
            return
        if tool_manager.is_active(ToolKind.FILL):
            if self.hover_cell:
                dest_rect = self.cell_screen_rect(*self.hover_cell)
                pygame.draw.rect(screen, (255, 255, 255), dest_rect, 1)
            return
        if tool_manager.is_active(ToolKind.RECT_FILL):
            rect = self.rect_fill_rect
            if rect is None and self.hover_cell:
                x, y = self.hover_cell
                rect = (x, y, x, y)
            if rect is not None:
                x1, y1, x2, y2 = rect
                pygame.draw.rect(screen, (255, 255, 255), self.cell_range_rect(x1, y1, x2, y2), 1)
            return
        if tool_manager.is_active(ToolKind.LINE):
            start = getattr(self, "line_start", None)
            end = getattr(self, "line_end", None) or self.hover_cell
            if start is not None and end is not None:
                for col, row in self.bresenham_line(start[0], start[1], end[0], end[1]):
                    pygame.draw.rect(
                        screen,
                        (255, 255, 255),
                        self.cell_screen_rect(col, row),
                        1,
                    )
            elif self.hover_cell:
                pygame.draw.rect(
                    screen,
                    (255, 255, 255),
                    self.cell_screen_rect(*self.hover_cell),
                    1,
                )
            return

        res = self.get_selected_brush()
        if not res:
            return
        _, tileset_data, src_rect = res
        if not tileset_data or not src_rect:
            return

        if not active_layer:
            return

        tile_w, tile_h = self.tile_size

        if active_layer.layer_type == "object":
            mouse_pos = pygame.mouse.get_pos()
            world_x, world_y = self.screen_to_world(mouse_pos)
            rs = self.editor.tilemap.render_scale

            dest_rect = self.world_rect_to_screen(world_x, world_y, src_rect[2] * rs, src_rect[3] * rs)
            pygame.draw.rect(screen, COLORS.warning, dest_rect, 2)

            try:
                sub_x, sub_y, sub_w, sub_h = src_rect[0], src_rect[1], src_rect[2], src_rect[3]
                if tileset_data.animation:
                    anim = tileset_data.animation
                    duration = anim.get("frame_duration_ms", 200)
                    fc = anim.get("frame_count", 1)
                    if duration > 0 and fc > 1:
                        frame_idx = int(pygame.time.get_ticks() / duration) % fc
                        if tileset_data.tileset_type == "object":
                            sheet_w = tileset_data.surface.get_width()
                            cols = max(1, sheet_w // sub_w) if sub_w > 0 else 1
                            sub_x = (frame_idx % cols) * sub_w
                            sub_y = (frame_idx // cols) * sub_h
                        else:
                            stride = anim.get("frame_stride", 1)
                            sheet_cols = max(1, tileset_data.surface.get_width() // tile_w) if tile_w > 0 else 1
                            var = ((sub_y // tile_h) * sheet_cols) + (sub_x // tile_w)
                            var += frame_idx * stride
                            sub_x = (var % sheet_cols) * tile_w
                            sub_y = (var // sheet_cols) * tile_h

                sub_r = Rect(sub_x, sub_y, sub_w, sub_h)
                if tileset_data.surface.get_rect().contains(sub_r):
                    if self.zoom_level != 1.0 or rs != 1.0:
                        if dest_rect.w <= 0 or dest_rect.h <= 0:
                            return
                        tile_surf = self._scaled_tile(tileset_data.surface, sub_r, dest_rect.size, alpha=128)
                    else:
                        tile_surf = tileset_data.surface.subsurface(sub_r).copy()
                        tile_surf.set_alpha(128)
                    screen.blit(tile_surf, dest_rect.topleft)
            except (ValueError, pygame.error):
                pass
        else:
            if not self.hover_cell:
                return

            eff_w, eff_h = self.effective_tile_size

            sel_w_tiles = src_rect[2] // tile_w
            sel_h_tiles = src_rect[3] // tile_h

            sheet_cols = max(1, tileset_data.surface.get_width() // tile_w) if tile_w > 0 else 1
            dice_pool = self._dice_pool(src_rect, tile_w, tile_h, sheet_cols)
            if dice_pool is not None:
                self._draw_dice_preview(screen, tileset_data, tile_w, tile_h, eff_w, eff_h, dice_pool, sheet_cols)
                return

            for y_off in range(sel_h_tiles):
                for x_off in range(sel_w_tiles):
                    col = self.hover_cell[0] + x_off
                    row = self.hover_cell[1] + y_off

                    dest_rect = self.cell_screen_rect(col, row)

                    pygame.draw.rect(screen, (255, 255, 255), dest_rect, 1)

                    try:
                        tex_x = src_rect[0] + (x_off * tile_w)
                        tex_y = src_rect[1] + (y_off * tile_h)

                        sub_r = Rect(tex_x, tex_y, tile_w, tile_h)

                        if self.zoom_level != 1.0:
                            if dest_rect.w <= 0 or dest_rect.h <= 0:
                                continue
                            tile_surf = self._scaled_tile(tileset_data.surface, sub_r, dest_rect.size, alpha=128)
                            if self.brush_flip_h or self.brush_flip_v:
                                tile_surf = pygame.transform.flip(tile_surf, self.brush_flip_h, self.brush_flip_v)
                        else:
                            tile_surf = tileset_data.surface.subsurface(sub_r).copy()
                            if self.brush_flip_h or self.brush_flip_v:
                                tile_surf = pygame.transform.flip(tile_surf, self.brush_flip_h, self.brush_flip_v)
                            tile_surf.set_alpha(128)
                        screen.blit(tile_surf, dest_rect)
                    except ValueError:
                        pass

    def _draw_alias_preview(self, screen, active_layer, tileset_index, tileset_data, pattern) -> None:

        if active_layer is None:
            return
        tile_w, tile_h = self.tile_size
        eff_w, eff_h = self.effective_tile_size
        sheet_cols = max(1, tileset_data.surface.get_width() // tile_w) if tile_w > 0 else 1
        ax, ay = self.hover_cell
        for dx, dy, variant_id in pattern.cells:
            col, row = ax + dx, ay + dy
            dest_rect = self.cell_screen_rect(col, row)
            pygame.draw.rect(screen, COLORS.accent, dest_rect, 1)
            try:
                sub_r = Rect((variant_id % sheet_cols) * tile_w, (variant_id // sheet_cols) * tile_h, tile_w, tile_h)
                if not tileset_data.surface.get_rect().contains(sub_r):
                    continue
                if self.zoom_level != 1.0:
                    if dest_rect.w <= 0 or dest_rect.h <= 0:
                        continue
                    tile_surf = self._scaled_tile(tileset_data.surface, sub_r, dest_rect.size, alpha=128)
                    if self.brush_flip_h or self.brush_flip_v:
                        tile_surf = pygame.transform.flip(tile_surf, self.brush_flip_h, self.brush_flip_v)
                else:
                    tile_surf = tileset_data.surface.subsurface(sub_r).copy()
                    if self.brush_flip_h or self.brush_flip_v:
                        tile_surf = pygame.transform.flip(tile_surf, self.brush_flip_h, self.brush_flip_v)
                    tile_surf.set_alpha(128)
                screen.blit(tile_surf, dest_rect)
            except (ValueError, pygame.error):
                pass
        tag = self.font_status.render(f"[Alias: {pattern.name}]", True, COLORS.accent)
        screen.blit(tag, (self.rect.x + 8, self.rect.y + 8))

    def _draw_dice_preview(
        self,
        screen,
        tileset_data,
        tile_w: int,
        tile_h: int,
        eff_w: float,
        eff_h: float,
        dice_pool: list[int],
        sheet_cols: int,
    ):

        col, row = self.hover_cell
        dest_rect = self.cell_screen_rect(col, row)
        pygame.draw.rect(screen, (255, 255, 255), dest_rect, 1)

        try:
            pressed = pygame.mouse.get_pressed()[0]
        except pygame.error:
            pressed = False
        if not pressed or not self.rect.collidepoint(pygame.mouse.get_pos()):
            return

        now = pygame.time.get_ticks()
        current = getattr(self, "_dice_preview_variant", None)
        if current not in dice_pool or now - getattr(self, "_dice_preview_at", 0) > 150:
            current = random.choice(dice_pool)
            self._dice_preview_variant = current
            self._dice_preview_at = now
        try:
            tex_x = (current % sheet_cols) * tile_w
            tex_y = (current // sheet_cols) * tile_h
            sub_r = Rect(tex_x, tex_y, tile_w, tile_h)
            if self.zoom_level != 1.0:
                if dest_rect.w <= 0 or dest_rect.h <= 0:
                    return
                tile_surf = self._scaled_tile(tileset_data.surface, sub_r, dest_rect.size, alpha=128)
            else:
                tile_surf = tileset_data.surface.subsurface(sub_r).copy()
                tile_surf.set_alpha(128)
            screen.blit(tile_surf, dest_rect)
        except ValueError:
            pass

    def grid_step(self) -> int:
        
        eff_w, eff_h = self.effective_tile_size
        cell_px = min(eff_w, eff_h) * self.zoom_level
        if cell_px <= 0:
            return 1
        return max(1, math.ceil(4 / cell_px))

    def _draw_grid(self, screen):
        eff_w, eff_h = self.effective_tile_size
        map_w, map_h = self.editor.tilemap.map_size

        map_world_w = map_w * eff_w
        map_world_h = map_h * eff_h

        (0 - self.scroll_x) * self.zoom_level + self.rect.x
        (0 - self.scroll_y) * self.zoom_level + self.rect.y

        map_world_w * self.zoom_level
        map_world_h * self.zoom_level

        visible_world_w = self.rect.width / self.zoom_level
        visible_world_h = self.rect.height / self.zoom_level

        start_col = math.floor(self.scroll_x / eff_w)
        end_col = math.floor((self.scroll_x + visible_world_w) / eff_w) + 1

        start_row = math.floor(self.scroll_y / eff_h)
        end_row = math.floor((self.scroll_y + visible_world_h) / eff_h) + 1

        step = self.grid_step()

        for col in range(start_col - (start_col % step), end_col + 1, step):
            x = self.grid_line_x(col)

            pygame.draw.line(
                screen,
                self.grid_color,
                (x, self.rect.y),
                (x, self.rect.bottom),
            )

        for row in range(start_row - (start_row % step), end_row + 1, step):
            y = self.grid_line_y(row)
            pygame.draw.line(
                screen,
                self.grid_color,
                (self.rect.x, y),
                (self.rect.right, y),
            )

    def _draw_map_boundary(self, screen):
        eff_w, eff_h = self.effective_tile_size
        ox, oy = self.editor.tilemap.offset
        map_w, map_h = self.editor.tilemap.map_size

        boundary = self.world_rect_to_screen(ox * eff_w, oy * eff_h, map_w * eff_w, map_h * eff_h)

        border_color = (100, 150, 255)
        border_width = max(2, int(3 * self.zoom_level))

        edges = (
            (
                self.rect.top <= boundary.top <= self.rect.bottom,
                (max(boundary.left, self.rect.left), boundary.top),
                (min(boundary.right, self.rect.right), boundary.top),
            ),
            (
                self.rect.top <= boundary.bottom <= self.rect.bottom,
                (max(boundary.left, self.rect.left), boundary.bottom),
                (min(boundary.right, self.rect.right), boundary.bottom),
            ),
            (
                self.rect.left <= boundary.left <= self.rect.right,
                (boundary.left, max(boundary.top, self.rect.top)),
                (boundary.left, min(boundary.bottom, self.rect.bottom)),
            ),
            (
                self.rect.left <= boundary.right <= self.rect.right,
                (boundary.right, max(boundary.top, self.rect.top)),
                (boundary.right, min(boundary.bottom, self.rect.bottom)),
            ),
        )

        for visible, start, end in edges:
            if visible:
                pygame.draw.line(screen, border_color, start, end, border_width)

        if self.zoom_level >= 0.5:
            font_size = max(10, int(12 * self.zoom_level))
            coord_font = FONTS.get_font(font_size)
            coord_color = (100, 200, 255)
            bg_color = (0, 0, 0, 180)

            if self.rect.collidepoint(boundary.topleft):
                coord_text = f"({ox}, {oy})"
                text_surf = coord_font.render(coord_text, True, coord_color)
                bg_surf = pygame.Surface(
                    (text_surf.get_width() + 4, text_surf.get_height() + 2),
                    pygame.SRCALPHA,
                )
                bg_surf.fill(bg_color)
                text_pos = (boundary.left + 4, boundary.top + 4)
                screen.blit(bg_surf, text_pos)
                screen.blit(text_surf, (text_pos[0] + 2, text_pos[1] + 1))

            end_x = ox + map_w
            end_y = oy + map_h
            br_point = (boundary.right, boundary.bottom)
            if self.rect.collidepoint(br_point):
                coord_text = f"({end_x}, {end_y})"
                text_surf = coord_font.render(coord_text, True, coord_color)
                bg_surf = pygame.Surface(
                    (text_surf.get_width() + 4, text_surf.get_height() + 2),
                    pygame.SRCALPHA,
                )
                bg_surf.fill(bg_color)
                text_pos = (
                    boundary.right - text_surf.get_width() - 6,
                    boundary.bottom - text_surf.get_height() - 6,
                )
                screen.blit(bg_surf, text_pos)
                screen.blit(text_surf, (text_pos[0] + 2, text_pos[1] + 1))

    def _draw_status_bar(self, screen):
        bar_h = 25
        bar_rect = Rect(0, self.editor.height - bar_h, self.editor.width, bar_h)
        pygame.draw.rect(screen, COLORS.header, bar_rect)
        pygame.draw.line(screen, COLORS.border_soft, (0, bar_rect.y), (self.editor.width, bar_rect.y))

        mouse_pos = pygame.mouse.get_pos()
        world_pos = self.screen_to_world(mouse_pos)
        grid_pos = self.get_grid_pos(mouse_pos)

        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        layer_name = active_layer.name if active_layer else "None"

        tileset_name = "-"
        if self.editor.tileset_widget and self.editor.tileset_widget.active_idx != -1:
            ts = self.editor.tileset_widget.tilesets[self.editor.tileset_widget.active_idx]
            tileset_name = ts.name

        can_undo = self.editor.tilemap.history.can_undo
        can_redo = self.editor.tilemap.history.can_redo
        zoom_pct = int(self.zoom_level * 100)
        parts = [
            f"World {world_pos}",
            f"Grid {grid_pos}",
            f"Zoom {zoom_pct}%",
            f"Layer {layer_name}",
            f"Tileset {tileset_name}",
        ]
        if self.editor.tool_manager.is_active(ToolKind.SELECT):
            if self.is_moving:
                parts.append("Tool: Moving")
            else:
                parts.append("Tool: Select")
            if (
                active_layer is not None
                and active_layer.layer_type == "image"
                and isinstance(active_layer.image_rect, dict)
            ):
                parts.append(self._image_selection_hint(active_layer))
                if self._image_drag_state and self._image_snap_hint:
                    parts.append(self._image_snap_hint)
        elif self.editor.tool_manager.is_active(ToolKind.ERASER):
            parts.append("Tool: Eraser")
        elif self.editor.tool_manager.is_active(ToolKind.FILL):
            parts.append("Tool: Fill")
        elif self.editor.tool_manager.is_active(ToolKind.RECT_FILL):
            if self.rect_fill_rect:
                x1, y1, x2, y2 = self.rect_fill_rect
                parts.append(f"Tool: Rect {x2 - x1 + 1}x{y2 - y1 + 1}")
            else:
                parts.append("Tool: Rect")
        elif self.editor.tool_manager.is_active(ToolKind.LINE):
            if getattr(self, "line_start", None) and getattr(self, "line_end", None):
                n = len(self.bresenham_line(self.line_start[0], self.line_start[1], self.line_end[0], self.line_end[1]))
                parts.append(f"Tool: Line {n}")
            else:
                parts.append("Tool: Line")
        elif self.editor.tool_manager.is_active(ToolKind.PICK):
            parts.append("Tool: Pick")
        elif self.editor.tool_manager.is_active(ToolKind.PAN):
            parts.append("Tool: Pan")
        else:
            parts.append("Tool: Paint")
        parts.append(f"Auto {'On' if self.editor.autotile_mode else 'Off'}")
        if self.eraser_size > 1:
            parts.append(f"Eraser {self.eraser_size}")
        if self.selection_rect:
            x1, y1, x2, y2 = self.selection_rect
            parts.append(f"Sel {x2 - x1 + 1}x{y2 - y1 + 1}")
        if self.clipboard:
            ct = len(self.clipboard.get("tiles", {})) + len(self.clipboard.get("objects", []))
            parts.append(f"Clip {ct}")
        parts.append(f"Undo {'Y' if can_undo else 'N'} / Redo {'Y' if can_redo else 'N'}")
        status_text = " | ".join(parts)
        txt = self.font_status.render(status_text, True, COLORS.text_dim)
        screen.blit(txt, (10, bar_rect.y + 5))

    def _tanim_paths(self, tileset_map: dict) -> list[str]:
        paths: list[str] = []
        for i in sorted(tileset_map.keys()):
            ts = tileset_map[i]
            p = getattr(ts, "path", "")
            paths.append(str(p) if p is not None else "")
        return paths

    def _ensure_tanim(self, tileset_data) -> dict:
        try:
            ts_widget = getattr(self.editor, "tileset_widget", None)
            cache = getattr(ts_widget, "_tanim_cache", None)
            if cache is None:
                return getattr(tileset_data, "tanim_clips", {}) or {}
            data_root = getattr(self.editor, "data_root", None)
            tanim, clips = cache.get_clips(getattr(tileset_data, "path", ""), data_root)
            tileset_data.tanim_path = tanim
            try:
                tileset_data.tanim_mtime = tanim.stat().st_mtime if tanim is not None and tanim.is_file() else -1.0
            except OSError:
                tileset_data.tanim_mtime = -1.0
            tileset_data.tanim_clips = clips
            return clips
        except Exception:
            return getattr(tileset_data, "tanim_clips", {}) or {}

    def _resolve_clip_cell(
        self,
        tileset_map: dict,
        paths: list[str],
        ttype: int,
        variant: int,
        tile: dict,
        x: int,
        y: int,
        time_ms: int,
    ) -> tuple[int, int, bool, str | None]:
        tileset_data = tileset_map.get(ttype)
        if tileset_data is None:
            return (ttype, variant, False, None)
        template_props = getattr(tileset_data, "tile_properties", {}) or {}
        base_props = template_props.get(int(variant), {}) or {}
        cell_props = tile.get("properties", {}) if isinstance(tile, dict) else {}
        clip_name = None
        if (
            isinstance(cell_props, dict)
            and isinstance(cell_props.get("anim_clip"), str)
            and cell_props["anim_clip"]
        ):
            clip_name = cell_props["anim_clip"]
        if (
            clip_name is None
            and isinstance(base_props, dict)
            and isinstance(base_props.get("anim_clip"), str)
            and base_props["anim_clip"]
        ):
            clip_name = base_props["anim_clip"]
        if not clip_name:
            return (ttype, variant, False, None)

        clips = self._ensure_tanim(tileset_data)
        clip = clips.get(clip_name) if isinstance(clips, dict) else None
        if clip is None and isinstance(tileset_map, dict):
            for other_ttype in sorted(tileset_map.keys()):
                if other_ttype == ttype:
                    continue
                other = tileset_map[other_ttype]
                other_clips = self._ensure_tanim(other)
                if isinstance(other_clips, dict) and clip_name in other_clips:
                    clip = other_clips[clip_name]
                    break
        if clip is None:
            return (ttype, variant, True, clip_name)

        try:
            n = len(clip.frames)
            if n == 0:
                return (ttype, variant, True, None)
            phase = clip_phase_for_cell(x, y, ttype, n) if clip.mode == MODE_RANDOM_START else 0
            frame = clip_frame_at(clip, float(time_ms), phase)
            if frame is None:
                return (ttype, variant, True, None)
            eff_ttype = resolve_clip_sheet(paths, frame.sheet)
            if eff_ttype is None or eff_ttype not in tileset_map:
                return (ttype, variant, True, None)
            return (eff_ttype, int(frame.variant), True, None)
        except Exception:
            return (ttype, variant, True, None)

    def _warn_unknown_clip(self, clip_name: str, ttype: int) -> None:
        if clip_name in self._warned_unknown_clips:
            return
        self._warned_unknown_clips.add(clip_name)
        try:
            self.editor.notifications.notify(
                f"Unknown anim_clip '{clip_name}' (tileset {ttype}) — showing static",
                color=(255, 165, 0),
                duration=4.0,
            )
        except Exception:
            pass

    def _object_frame_source(
        self,
        *,
        obj_w: int,
        obj_h: int,
        variant_id: int,
        tileset_data,
        base_surf: Surface,
        anim: dict | None,
        frame_idx: int,
        tile_w: int,
        tile_h: int,
    ) -> tuple[Rect, int, int]:
        """Source rect + draw size for an object animation frame.

        Mirrors the runtime: ``frame_regions`` + ``frame_span`` win over the
        legacy ``frames``/``frame_stride`` slicing when present.
        """
        regions = anim.get("frame_regions") if isinstance(anim, dict) else None
        if isinstance(regions, list) and regions:
            span = anim.get("frame_span")
            if isinstance(span, (list, tuple)) and len(span) == 2:
                try:
                    span_w, span_h = int(span[0]), int(span[1])
                except (TypeError, ValueError):
                    span_w, span_h = 1, 1
            else:
                span_w = max(1, (obj_w + tile_w - 1) // tile_w) if tile_w > 0 else 1
                span_h = max(1, (obj_h + tile_h - 1) // tile_h) if tile_h > 0 else 1
            span_w = max(1, span_w)
            span_h = max(1, span_h)
            region = regions[frame_idx % len(regions)]
            try:
                col, row = int(region[0]), int(region[1])
            except (TypeError, ValueError, IndexError):
                col, row = 0, 0
            src_rect = Rect(
                col * tile_w,
                row * tile_h,
                span_w * tile_w,
                span_h * tile_h,
            )
            frame_w = anim.get("frame_w")
            frame_h = anim.get("frame_h")
            try:
                out_w = int(frame_w) if frame_w else span_w * tile_w
                out_h = int(frame_h) if frame_h else span_h * tile_h
            except (TypeError, ValueError):
                out_w, out_h = span_w * tile_w, span_h * tile_h
            return src_rect, out_w, out_h

        if tileset_data.tileset_type == "object":
            sheet_w = base_surf.get_width()
            cols = max(1, sheet_w // obj_w) if obj_w > 0 else 1
            src_x = (frame_idx % cols) * obj_w
            src_y = (frame_idx // cols) * obj_h
            return Rect(src_x, src_y, obj_w, obj_h), obj_w, obj_h

        sheet_w = base_surf.get_width()
        sheet_cols = max(1, sheet_w // tile_w) if tile_w > 0 else 1
        stride = anim.get("frame_stride", 1) if anim else 1
        eff_var = variant_id + (frame_idx * stride)
        src_x = (eff_var % sheet_cols) * tile_w
        src_y = (eff_var // sheet_cols) * tile_h
        return Rect(src_x, src_y, obj_w, obj_h), obj_w, obj_h

    def render_map(self, surface: Surface):
        tilemap = self.editor.tilemap
        if not tilemap.initialized:
            return

        tile_w, tile_h = self.tile_size
        rs = tilemap.render_scale
        eff_w = tile_w * rs
        eff_h = tile_h * rs

        map_w, map_h = tilemap.map_size

        visible_world_w = self.rect.width / self.zoom_level
        visible_world_h = self.rect.height / self.zoom_level

        start_col = math.floor(self.scroll_x / eff_w)
        end_col = math.floor((self.scroll_x + visible_world_w) / eff_w) + 1

        start_row = math.floor(self.scroll_y / eff_h)
        end_row = math.floor((self.scroll_y + visible_world_h) / eff_h) + 1

        tileset_map = self._tileset_map()
        tanim_paths = self._tanim_paths(tileset_map)
        try:
            now_ms = int(pygame.time.get_ticks())
        except pygame.error:
            now_ms = 0

        rendered_layers = tilemap.layer_manager.get_rendered_layers()

        for layer in rendered_layers:
            if layer.opacity < 1.0:
                layer_surf = pygame.Surface((self.rect.width, self.rect.height), pygame.SRCALPHA)

                draw_offset_x = -self.rect.x
                draw_offset_y = -self.rect.y
            else:
                layer_surf = surface
                draw_offset_x = 0
                draw_offset_y = 0

            if layer.layer_type == "image":
                self._render_image_layer(layer_surf, layer, draw_offset_x, draw_offset_y)

            elif layer.layer_type == "tile":
                for x in range(start_col, end_col):
                    for y in range(start_row, end_row):
                        location = (x, y)

                        tile = layer.get_tile(location)
                        if not tile:
                            continue

                        ttype = int(tile["ttype"])

                        if ttype not in tileset_map:
                            continue

                        tileset_data = tileset_map[ttype]
                        base_surf = tileset_data.surface

                        variant_id = tile["variant"]
                        eff_ttype, eff_variant, clip_assigned, unknown_clip = self._resolve_clip_cell(
                            tileset_map, tanim_paths, ttype, int(variant_id), tile, x, y, now_ms
                        )
                        if unknown_clip:
                            self._warn_unknown_clip(unknown_clip, ttype)
                        if clip_assigned:
                            if eff_ttype != ttype and eff_ttype in tileset_map:
                                ttype = eff_ttype
                                tileset_data = tileset_map[ttype]
                                base_surf = tileset_data.surface
                            variant_id = eff_variant
                        elif tileset_data.animation:
                            anim = tileset_data.animation
                            duration = anim.get("frame_duration_ms", 0)
                            frame_count = anim.get("frame_count", 1)
                            if duration > 0 and frame_count > 0:
                                frame_idx = int(now_ms / duration) % frame_count
                                if anim.get("animation_mode") == "random_start_times":
                                    phase = hash((x, y, ttype)) % frame_count
                                    frame_idx = (frame_idx + phase) % frame_count
                                variant_id += frame_idx * anim.get("frame_stride", 1)

                        sheet_w = base_surf.get_width()

                        sheet_cols = max(1, sheet_w // tile_w)
                        src_x = (variant_id % sheet_cols) * tile_w
                        src_y = (variant_id // sheet_cols) * tile_h
                        src_rect = Rect(src_x, src_y, tile_w, tile_h)

                        flip_h, flip_v = self._tile_flip_flags(tile)
                        if flip_h or flip_v:
                            flipped = self._flipped_tile(base_surf, src_rect, flip_h, flip_v)
                            if flipped is None:
                                continue
                            base_surf = flipped
                            src_rect = Rect(0, 0, tile_w, tile_h)

                        dest_rect = self.cell_screen_rect(x, y)
                        dest_rect.move_ip(draw_offset_x, draw_offset_y)
                        dest_x, dest_y = dest_rect.topleft

                        if self.zoom_level != 1.0 or rs != 1.0:
                            scaled_w, scaled_h = dest_rect.size
                            if scaled_w <= 0 or scaled_h <= 0:
                                continue
                            if base_surf.get_rect().contains(src_rect):
                                scaled_sub = self._scaled_tile(base_surf, src_rect, (scaled_w, scaled_h))
                                layer_surf.blit(scaled_sub, (dest_x, dest_y))
                        else:
                            if base_surf.get_rect().contains(src_rect):
                                layer_surf.blit(base_surf, (dest_x, dest_y), area=src_rect)

            elif layer.layer_type == "object":
                for _obj_id, obj in layer.get_all_objects().items():
                    ttype = obj["ttype"]

                    if ttype not in tileset_map:
                        continue

                    tileset_data = tileset_map[ttype]
                    base_surf = tileset_data.surface

                    variant_id = obj["variant"]
                    area = obj["area"]
                    obj_x, obj_y = area["x"], area["y"]
                    obj_w, obj_h = area["w"], area["h"]

                    anim = obj.get("animation") or tileset_data.animation
                    regions = anim.get("frame_regions") if isinstance(anim, dict) else None
                    has_regions = isinstance(regions, list) and len(regions) > 0
                    frame_idx = 0
                    if anim and anim.get("enabled", True):
                        duration = anim.get("frame_duration_ms", 200)
                        speed = float(anim.get("speed", 1.0))
                        if speed > 0:
                            duration = max(1, int(duration / speed))
                        frame_count = int(anim.get("frame_count", 1))
                        if duration > 0 and frame_count > 1:
                            frame_ms = pygame.time.get_ticks()
                            frame_idx = int(frame_ms / duration) % frame_count
                            if anim.get("animation_mode") == "random_start_times" or anim.get("random_phase"):
                                phase = hash((obj_x, obj_y, ttype, str(_obj_id))) % frame_count
                                frame_idx = (frame_idx + phase) % frame_count

                            custom_frames = anim.get("frames")
                            if (
                                not has_regions
                                and isinstance(custom_frames, list)
                                and len(custom_frames) > 0
                            ):
                                try:
                                    frame_idx = int(custom_frames[frame_idx % len(custom_frames)])
                                except (ValueError, TypeError):
                                    pass

                    src_rect, out_w, out_h = self._object_frame_source(
                        obj_w=obj_w,
                        obj_h=obj_h,
                        variant_id=variant_id,
                        tileset_data=tileset_data,
                        base_surf=base_surf,
                        anim=anim,
                        frame_idx=frame_idx,
                        tile_w=tile_w,
                        tile_h=tile_h,
                    )

                    dest_rect = self.world_rect_to_screen(obj_x * rs, obj_y * rs, out_w * rs, out_h * rs)
                    dest_rect.move_ip(draw_offset_x, draw_offset_y)
                    dest_x, dest_y = dest_rect.topleft

                    if self.zoom_level != 1.0 or rs != 1.0:
                        if dest_rect.w <= 0 or dest_rect.h <= 0:
                            continue
                        if base_surf.get_rect().contains(src_rect):
                            scaled_sub = self._scaled_tile(base_surf, src_rect, dest_rect.size)
                            layer_surf.blit(scaled_sub, (dest_x, dest_y))
                    else:
                        if base_surf.get_rect().contains(src_rect):
                            layer_surf.blit(base_surf, (dest_x, dest_y), area=src_rect)

            if layer.opacity < 1.0:
                layer_surf.set_alpha(int(layer.opacity * 255))
                surface.blit(layer_surf, (self.rect.x, self.rect.y))

    def _get_image_surface(self, image_path: str | None) -> Surface | None:
        if not image_path:
            return None
        if image_path not in self._image_cache:
            try:
                self._image_cache[image_path] = pygame.image.load(image_path).convert_alpha()
            except (pygame.error, OSError):
                self._image_cache[image_path] = None
        return self._image_cache[image_path]

    def _image_screen_rect(self, image_rect: dict[str, int]) -> Rect:
        rs = self.editor.tilemap.render_scale
        return self.world_rect_to_screen(
            image_rect["x"] * rs,
            image_rect["y"] * rs,
            image_rect["w"] * rs,
            image_rect["h"] * rs,
        )

    def _blit_image_rect(
        self,
        layer_surf: Surface,
        layer,
        image_rect: dict[str, int],
        cache_tag: int | str,
        draw_offset_x: int,
        draw_offset_y: int,
    ) -> None:
        try:
            rect = self._image_screen_rect(image_rect)
        except (KeyError, TypeError):
            return
        if rect.w <= 0 or rect.h <= 0:
            return
        rect.move_ip(draw_offset_x, draw_offset_y)
        image = self._get_image_surface(layer.image_path)
        if image is None:
            pygame.draw.rect(layer_surf, COLORS.danger, rect, 2)
            pygame.draw.line(layer_surf, COLORS.danger, rect.topleft, rect.bottomright, 2)
            pygame.draw.line(layer_surf, COLORS.danger, rect.topright, rect.bottomleft, 2)
            label = self.font_status.render("Missing image", True, COLORS.danger)
            layer_surf.blit(label, (rect.x + 4, rect.y + 4))
            return

        if image.get_size() == rect.size:
            layer_surf.blit(image, rect)
        else:
            cache_key = (id(layer), cache_tag, rect.size, layer.image_path)
            scaled = self._scaled_image_cache.get(cache_key)
            if scaled is None or scaled.get_size() != rect.size:
                scaled = pygame.transform.scale(image, rect.size)
                for k in list(self._scaled_image_cache.keys()):
                    if k[0] == id(layer):
                        self._scaled_image_cache.pop(k, None)
                self._scaled_image_cache[cache_key] = scaled
            layer_surf.blit(scaled, rect)

    def _render_image_layer(self, layer_surf: Surface, layer, draw_offset_x: int, draw_offset_y: int) -> None:
        image_rect = layer.image_rect
        if not image_rect:
            return
        self._blit_image_rect(layer_surf, layer, image_rect, "base", draw_offset_x, draw_offset_y)
        for placement in layer.image_placements:
            self._blit_image_rect(
                layer_surf,
                layer,
                {"x": placement.x, "y": placement.y, "w": placement.w, "h": placement.h},
                placement.pid,
                draw_offset_x,
                draw_offset_y,
            )

    def _active_image_layer(self):
        layer = self.editor.tilemap.layer_manager.get_active_layer()
        if (
            layer
            and layer.layer_type == "image"
            and isinstance(layer.image_rect, dict)
            and all(k in layer.image_rect for k in ("x", "y", "w", "h"))
        ):
            return layer
        return None

    def _image_hit_stack(self, layer, screen_pos) -> list[tuple[int | None, dict]]:
        
        stack: list[tuple[int | None, dict]] = []
        for placement in reversed(layer.image_placements):
            try:
                rect = self._image_screen_rect({"x": placement.x, "y": placement.y, "w": placement.w, "h": placement.h})
            except (KeyError, TypeError):
                continue
            if rect.collidepoint(screen_pos):
                stack.append((placement.pid, {"x": placement.x, "y": placement.y, "w": placement.w, "h": placement.h}))
        if isinstance(layer.image_rect, dict):
            try:
                base_rect = self._image_screen_rect(layer.image_rect)
            except (KeyError, TypeError):
                base_rect = None
            if base_rect is not None and base_rect.collidepoint(screen_pos):
                stack.append((None, dict(layer.image_rect)))
        return stack

    def _selected_image_target(self, layer) -> tuple[bool, int | None, dict | None]:
        
        pid = self._image_selection_for(layer)
        if pid is not None:
            placement = layer.get_placement(pid)
            if placement is not None:
                return (
                    True,
                    placement.pid,
                    {
                        "x": placement.x,
                        "y": placement.y,
                        "w": placement.w,
                        "h": placement.h,
                    },
                )
        if isinstance(layer.image_rect, dict):
            return False, None, dict(layer.image_rect)
        return False, None, None

    def _assign_target_rect(self, layer, is_copy: bool, pid: int | None, rect: dict) -> bool:
        if is_copy:
            placement = layer.get_placement(pid) if pid is not None else None
            if placement is None:
                return False
            placement.x, placement.y, placement.w, placement.h = (
                rect["x"],
                rect["y"],
                rect["w"],
                rect["h"],
            )
            return True
        layer.image_rect = dict(rect)
        return True

    def _image_selection_hint(self, layer) -> str:
        total = 1 + len(layer.image_placements)
        pid = self._image_selection_for(layer)
        if pid is None:
            return f"Image base 1/{total} [d]duplicate click=cycle"
        index = layer.placement_index(pid)
        shown = index + 2 if index >= 0 else total
        return f"Image copy {shown}/{total} [d]duplicate [Del]remove click=cycle"

    @staticmethod
    def _snap_image_point(x: float, y: float, tile_size: tuple) -> tuple[int, int]:

        tw, th = tile_size
        if tw and tw > 0:
            x = round(x / tw) * tw
        if th and th > 0:
            y = round(y / th) * th
        return int(x), int(y)


    _IMAGE_TOUCH_TOL = 4

    def _placement_touch_hint(self, layer, is_copy: bool, pid: int | None, rect: dict) -> str | None:
        
        tol = self._IMAGE_TOUCH_TOL
        x, y, w, h = rect["x"], rect["y"], rect["w"], rect["h"]
        left, right, top, bottom = x, x + w, y, y + h
        labels: list[tuple[int | None, dict]] = [(None, layer.image_rect)]
        labels += [(p.pid, {"x": p.x, "y": p.y, "w": p.w, "h": p.h}) for p in layer.image_placements]
        total = len(labels)
        for i, (other_pid, other) in enumerate(labels):
            if not isinstance(other, dict):
                continue
            if is_copy and other_pid == pid:
                continue
            if not is_copy and other_pid is None:
                continue
            try:
                ox, oy, ow, oh = other["x"], other["y"], other["w"], other["h"]
            except (KeyError, TypeError):
                continue
            o_left, o_right, o_top, o_bottom = ox, ox + ow, oy, oy + oh
            shares_vertical_edge = max(top, o_top) < min(bottom, o_bottom) and (
                abs(left - o_right) <= tol or abs(right - o_left) <= tol
            )
            shares_horizontal_edge = max(left, o_left) < min(right, o_right) and (
                abs(top - o_bottom) <= tol or abs(bottom - o_top) <= tol
            )
            if not (shares_vertical_edge or shares_horizontal_edge):
                continue
            return f"touches {'base' if i == 0 else f'copy {i + 1}/{total}'}"
        return None

    def _draw_active_image_layer_selection(self, screen: Surface) -> None:
        layer = self._active_image_layer()
        if not layer or not self.editor.tool_manager.is_active(ToolKind.SELECT):
            return
        is_copy, pid, _ = self._selected_image_target(layer)
        selected_pid = pid if is_copy else None
        order: list[tuple[int | None, dict]] = [(None, layer.image_rect)]
        order += [(p.pid, {"x": p.x, "y": p.y, "w": p.w, "h": p.h}) for p in layer.image_placements]
        width = max(1, int(2 * self.zoom_level))
        for entry_pid, rect_dict in order:
            try:
                rect = self._image_screen_rect(rect_dict)
            except (KeyError, TypeError):
                continue
            if entry_pid == selected_pid or (entry_pid is None and selected_pid is None):
                color = COLORS.accent if not layer.locked else COLORS.text_muted
                pygame.draw.rect(screen, color, rect, width)
                if not layer.locked:
                    self._draw_image_handles(screen, rect, color)
            else:
                pygame.draw.rect(screen, COLORS.border_soft, rect, 1)

    def _draw_image_handles(self, screen: Surface, rect: Rect, color) -> None:
        hsize = max(4, int(6 * self.zoom_level))
        for px, py in self._image_handle_points(rect):
            handle_rect = Rect(px - hsize, py - hsize, hsize * 2, hsize * 2)
            pygame.draw.rect(screen, COLORS.text, handle_rect)
            pygame.draw.rect(screen, color, handle_rect, 1)

    @staticmethod
    def _image_handle_points(rect: Rect) -> list[tuple[int, int]]:
        return [
            (rect.left, rect.top),
            (rect.centerx, rect.top),
            (rect.right, rect.top),
            (rect.left, rect.centery),
            (rect.right, rect.centery),
            (rect.left, rect.bottom),
            (rect.centerx, rect.bottom),
            (rect.right, rect.bottom),
        ]

    def _get_image_handle_at(self, image_rect: dict[str, int], screen_pos) -> str | None:
        rect = self._image_screen_rect(image_rect)
        hs = max(4, int(6 * self.zoom_level))
        d = hs * 2
        handles = {
            "tl": Rect(rect.left - hs, rect.top - hs, d, d),
            "t": Rect(rect.centerx - hs, rect.top - hs, d, d),
            "tr": Rect(rect.right - hs, rect.top - hs, d, d),
            "l": Rect(rect.left - hs, rect.centery - hs, d, d),
            "r": Rect(rect.right - hs, rect.centery - hs, d, d),
            "bl": Rect(rect.left - hs, rect.bottom - hs, d, d),
            "b": Rect(rect.centerx - hs, rect.bottom - hs, d, d),
            "br": Rect(rect.right - hs, rect.bottom - hs, d, d),
        }
        for name, handle_rect in handles.items():
            if handle_rect.collidepoint(screen_pos):
                return name
        return None

    def _screen_to_image_world(self, screen_pos) -> tuple[float, float]:
        wx, wy = self._screen_to_world_float(screen_pos)
        rs = self.editor.tilemap.render_scale
        return (wx / rs, wy / rs) if rs else (wx, wy)

    def _clear_image_drag(self, restore: bool = False) -> None:
        layer = self._active_image_layer()
        if restore and layer and self._image_original_rect:
            is_copy, pid = self._image_drag_target
            self._assign_target_rect(layer, is_copy, pid, self._image_original_rect)
        self._image_drag_state = None
        self._image_drag_handle = None
        self._image_original_rect = None
        self._image_drag_start = None
        self._image_drag_target = (False, None)
        self._image_snap_hint = None
        self._image_history_pending = False

    def _finish_image_drag(self) -> None:
        self._clear_image_drag()

    @staticmethod
    def _resize_rect_dict(original: dict[str, int], handle: str, point: tuple[float, float]) -> dict[str, int]:
        min_size = 8
        left, top = original["x"], original["y"]
        right = left + original["w"]
        bottom = top + original["h"]
        px, py = int(point[0]), int(point[1])
        if "l" in handle:
            left = min(px, right - min_size)
        if "r" in handle:
            right = max(px, left + min_size)
        if "t" in handle:
            top = min(py, bottom - min_size)
        if "b" in handle:
            bottom = max(py, top + min_size)
        return {"x": left, "y": top, "w": right - left, "h": bottom - top}

    def _update_image_resize(self, layer, point: tuple[float, float]) -> None:
        original = self._image_original_rect
        handle = self._image_drag_handle
        if not original or not handle:
            return
        is_copy, pid = self._image_drag_target
        self._assign_target_rect(layer, is_copy, pid, self._resize_rect_dict(original, handle, point))

    def _duplicate_selected_placement(self, layer) -> None:
        """Duplicate selection offset by 16px."""
        is_copy, pid, rect = self._selected_image_target(layer)
        if rect is None:
            return
        self.editor.tilemap.capture_history("Duplicate Image Copy")
        new_pid = layer.add_placement({"x": rect["x"] + 16, "y": rect["y"] + 16, "w": rect["w"], "h": rect["h"]})
        if new_pid >= 0:
            self._image_placement_pid = new_pid
            self._image_placement_layer = layer
        else:
            self.editor.notifications.notify("Could not duplicate image copy", duration=2.0)

    def _cycle_image_selection(self, layer, mouse_pos) -> None:
        """Select rect under cursor. Repeat clicks cycle."""
        stack = self._image_hit_stack(layer, mouse_pos)
        if not stack:
            self._image_placement_pid = None
            self._image_placement_layer = None
            return
        current = self._image_placement_pid
        pids = [pid for pid, _ in stack]
        if current in pids:
            nxt = pids[(pids.index(current) + 1) % len(pids)]
        else:
            nxt = pids[0]
        self._image_placement_pid = nxt
        self._image_placement_layer = layer

    def _image_selection_for(self, layer):
        
        if self._image_placement_pid is None:
            return None
        if self._image_placement_layer is not layer:
            self._image_placement_pid = None
            self._image_placement_layer = None
            return None
        if layer.get_placement(self._image_placement_pid) is None:
            self._image_placement_pid = None
            self._image_placement_layer = None
            return None
        return self._image_placement_pid

    def has_image_selection(self) -> bool:
        
        layer = self._active_image_layer()
        if layer is None:
            return False
        return self._image_selection_for(layer) is not None

    def _handle_image_layer_event(self, event: pygame.event.Event) -> bool:
        layer = self._active_image_layer()
        if not layer:
            return False
        mouse_pos = pygame.mouse.get_pos()
        is_hovering = self.rect.collidepoint(mouse_pos)

        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE and self._image_drag_state:
                self._clear_image_drag(restore=True)
                return True
            if event.key in (pygame.K_f, pygame.K_q):
                return True
            if event.key in (pygame.K_DELETE, pygame.K_BACKSPACE):
                pid = self._image_selection_for(layer)
                if pid is not None and not layer.locked:
                    self.editor.tilemap.capture_history("Remove Image Copy")
                    layer.remove_placement(pid)
                    self._image_placement_pid = None
                    self._image_placement_layer = None
                return True
            if event.key == pygame.K_d and not (
                pygame.key.get_mods() & (pygame.KMOD_LCTRL | pygame.KMOD_RCTRL | pygame.KMOD_LMETA | pygame.KMOD_RMETA)
            ):
                if layer.locked:
                    return True
                self._duplicate_selected_placement(layer)
                return True
            mods = pygame.key.get_mods()
            if event.key in (pygame.K_a, pygame.K_c, pygame.K_x, pygame.K_v) and (
                mods & (pygame.KMOD_LCTRL | pygame.KMOD_RCTRL | pygame.KMOD_LMETA | pygame.KMOD_RMETA)
            ):
                return True

        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and is_hovering:
            if self._is_pan_event(event):
                return False
            if self.editor.tool_manager.is_active(ToolKind.SELECT):
                if layer.locked:
                    return True
                is_copy, pid, rect = self._selected_image_target(layer)
                if rect is None:
                    return True
                try:
                    handle = self._get_image_handle_at(rect, mouse_pos)
                except (KeyError, TypeError):
                    return True
                if handle:
                    self._image_drag_state = "resizing"
                    self._image_drag_handle = handle
                    self._image_drag_target = (is_copy, pid)
                    self._image_original_rect = dict(rect)
                    self._image_drag_start = self._screen_to_image_world(mouse_pos)
                    return True
                stack = self._image_hit_stack(layer, mouse_pos)
                if stack:
                    self._cycle_image_selection(layer, mouse_pos)
                    is_copy, pid, rect = self._selected_image_target(layer)
                    if rect is None:
                        return True
                    self._image_drag_state = "moving"
                    self._image_drag_handle = None
                    self._image_drag_target = (is_copy, pid)
                    self._image_original_rect = dict(rect)
                    self._image_drag_start = self._screen_to_image_world(mouse_pos)
                else:
                    self._image_placement_pid = None
                    self._image_placement_layer = None
                return True
            if not self.editor.tool_manager.is_active(ToolKind.SELECT):
                self.editor.notifications.notify(
                    "Image layers are edited with Select and Replace Image…",
                    duration=2.0,
                )
                return True

        if event.type == pygame.MOUSEMOTION and self._image_drag_state:
            if not self._image_history_pending:
                target = self._image_drag_target
                self.editor.tilemap.capture_history("Edit Image Copy" if target[0] else "Edit Image Layer")
                self._image_history_pending = True
            grid_snap = bool(pygame.key.get_mods() & pygame.KMOD_SHIFT)
            if self._image_drag_state == "moving" and self._image_original_rect and self._image_drag_start:
                px, py = self._screen_to_image_world(mouse_pos)
                sx, sy = self._image_drag_start
                is_copy, pid = self._image_drag_target
                moved = {
                    **self._image_original_rect,
                    "x": int(self._image_original_rect["x"] + px - sx),
                    "y": int(self._image_original_rect["y"] + py - sy),
                }
                if grid_snap:
                    moved["x"], moved["y"] = self._snap_image_point(moved["x"], moved["y"], self.tile_size)
                self._assign_target_rect(layer, is_copy, pid, moved)
                self._image_snap_hint = self._placement_touch_hint(layer, is_copy, pid, moved)
            elif self._image_drag_state == "resizing":
                point = self._screen_to_image_world(mouse_pos)
                if grid_snap:
                    point = self._snap_image_point(point[0], point[1], self.tile_size)
                self._update_image_resize(layer, point)
                is_copy, pid = self._image_drag_target
                _, _, current = self._selected_image_target(layer)
                self._image_snap_hint = (
                    self._placement_touch_hint(layer, is_copy, pid, current) if current is not None else None
                )
            return True

        if event.type == pygame.MOUSEBUTTONUP and event.button == 1 and self._image_drag_state:
            self._finish_image_drag()
            return True

        return event.type == pygame.MOUSEBUTTONDOWN and event.button == 3 and is_hovering

    def _draw_eraser_overlay(self, screen):
        if self.eraser_overlay_timer <= 0:
            return

        dt = self.editor.clock.get_time()
        self.eraser_overlay_timer -= dt

        alpha = min(255, self.eraser_overlay_timer // 2)
        if alpha <= 0:
            return

        text = f"Eraser Size: {self.eraser_size}"
        surf = self.font_overlay.render(text, True, (255, 255, 255))
        surf.set_alpha(alpha)

        rect = surf.get_rect(center=(self.rect.centerx, self.rect.bottom - 100))
        bg_rect = rect.inflate(20, 10)
        bg = pygame.Surface((bg_rect.width, bg_rect.height), pygame.SRCALPHA)
        pygame.draw.rect(bg, (0, 0, 0, alpha // 2), bg.get_rect(), border_radius=10)

        screen.blit(bg, bg_rect)
        screen.blit(surf, rect)

    def _draw_selection_rect(self, screen):

        if not self.selection_rect:
            return

        rs = self.editor.tilemap.render_scale
        x1, y1, x2, y2 = self.selection_rect
        px_off, py_off = 0, 0

        if self.is_moving:
            dx, dy = self.move_delta
            active_layer = self.editor.tilemap.layer_manager.get_active_layer()
            if active_layer and active_layer.layer_type == "tile":
                x1 += dx
                y1 += dy
                x2 += dx
                y2 += dy
            else:
                tile_w, tile_h = self.tile_size
                grid_dx = int(dx // tile_w) if tile_w else 0
                grid_dy = int(dy // tile_h) if tile_h else 0
                x1 += grid_dx
                y1 += grid_dy
                x2 += grid_dx
                y2 += grid_dy

                px_off = int(dx - grid_dx * tile_w) * rs
                py_off = int(dy - grid_dy * tile_h) * rs

        sel_rect = self.cell_range_rect(x1, y1, x2, y2)
        sel_rect.x += round(px_off * self.zoom_level)
        sel_rect.y += round(py_off * self.zoom_level)

        if not self.is_selecting and sel_rect.w > 0 and sel_rect.h > 0:
            fill_surf = pygame.Surface((sel_rect.w, sel_rect.h), pygame.SRCALPHA)
            fill_surf.fill((100, 180, 255, 40))
            screen.blit(fill_surf, sel_rect.topleft)

        border_color = (100, 180, 255) if not self.is_moving else (255, 200, 50)
        dash_len = 6
        gap_len = 4

        for edge_y in [sel_rect.top, sel_rect.bottom - 1]:
            x = sel_rect.left
            while x < sel_rect.right:
                end = min(x + dash_len, sel_rect.right)
                pygame.draw.line(screen, border_color, (x, edge_y), (end, edge_y), 2)
                x += dash_len + gap_len

        for edge_x in [sel_rect.left, sel_rect.right - 1]:
            y = sel_rect.top
            while y < sel_rect.bottom:
                end = min(y + dash_len, sel_rect.bottom)
                pygame.draw.line(screen, border_color, (edge_x, y), (edge_x, end), 2)
                y += dash_len + gap_len

    def _node_to_screen(self, nx: int, ny: int) -> tuple[int, int]:
        sx = (nx - self.scroll_x) * self.zoom_level + self.rect.x
        sy = (ny - self.scroll_y) * self.zoom_level + self.rect.y
        return int(sx), int(sy)

    def _node_screen_size(self, nw: int, nh: int) -> tuple[int, int]:
        rs = self.editor.tilemap.render_scale
        return int(nw * rs * self.zoom_level), int(nh * rs * self.zoom_level)

    def _draw_nodes(self, screen):
        nm = getattr(self.editor, "node_manager", None)
        if not nm or not nm.nodes:
            return

        editing = self.editor.node_editing_mode
        showing = self.editor.show_nodes

        node_type_colors = {
            "area": (80, 220, 120),
            "spawn": (80, 140, 240),
            "portal": (180, 80, 220),
            "npc": (240, 140, 60),
            "checkpoint": (60, 200, 200),
            "item": (220, 200, 60),
            "particle_emitter": (240, 140, 200),
        }

        visible = editing or showing
        if not visible:
            return
        active = nm.get_active_node() if visible else None
        for node in nm.nodes.values():
            sx, sy = self._node_to_screen(node.area.x, node.area.y)
            sw, sh = self._node_screen_size(node.area.w, node.area.h)

            if not self.rect.colliderect(Rect(sx, sy, sw, sh)):
                continue

            is_active = visible and active is not None and active.node_id == node.node_id
            if editing:
                alpha = 180 if is_active else 80
            elif showing:
                alpha = 140 if is_active else 70
            else:
                alpha = 40

            color = node_type_colors.get(node.node_type, (80, 220, 120))

            fill = pygame.Surface((sw, sh), pygame.SRCALPHA)
            fill.fill((*color, alpha // 2))
            screen.blit(fill, (sx, sy))

            border_color = (*color, alpha)
            pygame.draw.rect(
                screen,
                border_color,
                Rect(sx, sy, sw, sh),
                max(1, int(2 * self.zoom_level)),
            )

            if visible:
                label = self.font_status.render(node.name, True, (255, 255, 255))
                label_bg = pygame.Surface((label.get_width() + 4, label.get_height() + 2), pygame.SRCALPHA)
                label_bg.fill((0, 0, 0, 160))
                screen.blit(label_bg, (sx, sy - label.get_height() - 2))
                screen.blit(label, (sx + 2, sy - label.get_height() - 1))

            if is_active and editing:
                self._draw_node_handles(screen, Rect(sx, sy, sw, sh), color)

        self._draw_particle_previews(screen)

    def _particle_node_visible(self, node) -> bool:

        return node.node_type == "particle_emitter" and not node.properties.get("_hidden")

    def _update_particle_previews(self):
        now = pygame.time.get_ticks()
        dt = min((now - self._last_preview_time) / 1000.0, MAX_DT) if self._last_preview_time > 0 else 0.016
        self._last_preview_time = now

        nm = getattr(self.editor, "node_manager", None)
        if not nm or not self.editor.node_editing_mode or not getattr(self.editor, "show_particles", True):
            self._particle_previews.clear()
            return

        rs = self.editor.tilemap.render_scale
        wanted = {node.node_id: node for node in nm.nodes.values() if self._particle_node_visible(node)}
        for node_id in list(self._particle_previews):
            if node_id not in wanted:
                del self._particle_previews[node_id]
        for node_id, node in wanted.items():
            preview = self._particle_previews.get(node_id)
            if preview is None:
                preview = self._particle_previews[node_id] = ParticlePreview(dict(node.properties))
            area = (node.area.x, node.area.y, node.area.w * rs, node.area.h * rs)
            preview.update(dt, *area)
            preview.refill_field(*area)

    def _draw_particle_previews(self, screen):
        if not self.editor.node_editing_mode:
            return
        if not getattr(self.editor, "show_particles", True):
            return
        nm = getattr(self.editor, "node_manager", None)
        if not nm:
            return
        for node_id, preview in self._particle_previews.items():
            node = nm.nodes.get(node_id)
            if node is None or not self._particle_node_visible(node):
                continue
            preview.draw(screen, self.scroll_x, self.scroll_y, self.zoom_level, self.rect)

    def reset_particle_preview(self, node_id: str, config: dict) -> None:
        pv = self._particle_previews.get(node_id)
        if pv:
            pv.reset(dict(config))
        else:
            self._particle_previews[node_id] = ParticlePreview(dict(config))

    def _draw_node_handles(self, screen, rect: Rect, border_color: tuple[int, int, int] = (80, 220, 80)):
        hs = 6
        hsize = max(4, int(hs * self.zoom_level))
        positions = [
            (rect.left, rect.top),
            (rect.centerx, rect.top),
            (rect.right, rect.top),
            (rect.left, rect.centery),
            (rect.right, rect.centery),
            (rect.left, rect.bottom),
            (rect.centerx, rect.bottom),
            (rect.right, rect.bottom),
        ]
        for px, py in positions:
            hr = Rect(px - hsize, py - hsize, hsize * 2, hsize * 2)
            pygame.draw.rect(screen, (255, 255, 255), hr)
            pygame.draw.rect(screen, border_color, hr, 1)

    def _get_node_handle_at(self, node, screen_pos) -> str | None:
        sx, sy = self._node_to_screen(node.area.x, node.area.y)
        sw, sh = self._node_screen_size(node.area.w, node.area.h)
        r = Rect(sx, sy, sw, sh)
        hs = max(4, int(6 * self.zoom_level))
        d = hs * 2
        handles = {
            "tl": Rect(r.left - hs, r.top - hs, d, d),
            "t": Rect(r.centerx - hs, r.top - hs, d, d),
            "tr": Rect(r.right - hs, r.top - hs, d, d),
            "l": Rect(r.left - hs, r.centery - hs, d, d),
            "r": Rect(r.right - hs, r.centery - hs, d, d),
            "bl": Rect(r.left - hs, r.bottom - hs, d, d),
            "b": Rect(r.centerx - hs, r.bottom - hs, d, d),
            "br": Rect(r.right - hs, r.bottom - hs, d, d),
        }
        sp = pygame.Vector2(screen_pos)
        for name, hrect in handles.items():
            if hrect.collidepoint(sp):
                return name
        return None

    def _get_node_at_screen(self, nm, mouse_pos):
        for node in nm.nodes.values():
            sx, sy = self._node_to_screen(node.area.x, node.area.y)
            sw, sh = self._node_screen_size(node.area.w, node.area.h)
            if Rect(sx, sy, sw, sh).collidepoint(mouse_pos):
                return node
        return None

    def _screen_to_world_float(self, pos):
        wx = (pos[0] - self.rect.x) / self.zoom_level + self.scroll_x
        wy = (pos[1] - self.rect.y) / self.zoom_level + self.scroll_y
        return wx, wy

    def _start_node_drag(self, mouse_pos, node):
        self._node_drag_state = "moving"
        self._node_drag_tracker.begin(
            mouse_pos,
            self.zoom_level,
            self.scroll_x,
            self.scroll_y,
            self.rect.x,
            self.rect.y,
        )
        self._node_original_rect = NodeRect(
            node.area.x,
            node.area.y,
            node.area.w,
            node.area.h,
        )

    def _update_node_drag(self, mouse_pos) -> bool:
        nm = getattr(self.editor, "node_manager", None)
        if not nm:
            return False
        active = nm.get_active_node()
        if not active or not self._node_original_rect or self._node_drag_state != "moving":
            return False
        orig = self._node_original_rect
        dx, dy = self._node_drag_tracker.update(
            mouse_pos,
            self.zoom_level,
            self.scroll_x,
            self.scroll_y,
            self.rect.x,
            self.rect.y,
        )
        active.area.x = int(orig.x + dx)
        active.area.y = int(orig.y + dy)
        return True

    def _clear_node_drag(self):
        self._node_drag_state = None
        self._node_drag_handle = None
        self._node_original_rect = None
        self._node_drag_tracker.reset()

    def _handle_show_node_event(self, event) -> bool:
        nm = getattr(self.editor, "node_manager", None)
        if not nm or not nm.nodes:
            return False

        mouse_pos = pygame.mouse.get_pos()
        is_hover = self.rect.collidepoint(mouse_pos)

        if event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 1 and is_hover:
                active = nm.get_active_node()

                if active:
                    sw, sh = self._node_screen_size(active.area.w, active.area.h)
                    sx, sy = self._node_to_screen(active.area.x, active.area.y)
                    if Rect(sx, sy, sw, sh).collidepoint(mouse_pos):
                        self._start_node_drag(mouse_pos, active)
                        return True

                    for node in nm.nodes.values():
                        if node.node_id == active.node_id:
                            continue
                        nsx, nsy = self._node_to_screen(node.area.x, node.area.y)
                        nsw, nsh = self._node_screen_size(node.area.w, node.area.h)
                        if Rect(nsx, nsy, nsw, nsh).collidepoint(mouse_pos):
                            nm.set_active_node(node.node_id)
                            return True
                else:
                    for node in nm.nodes.values():
                        nsx, nsy = self._node_to_screen(node.area.x, node.area.y)
                        nsw, nsh = self._node_screen_size(node.area.w, node.area.h)
                        if Rect(nsx, nsy, nsw, nsh).collidepoint(mouse_pos):
                            nm.set_active_node(node.node_id)
                            return True

                    nm.set_active_node(None)
                return False

        elif event.type == pygame.MOUSEBUTTONUP:
            if event.button == 1 and self._node_drag_state is not None:
                self._clear_node_drag()
                return True

        elif event.type == pygame.MOUSEMOTION:
            if self._node_drag_state is not None and is_hover:
                self._update_node_drag(mouse_pos)
                return True

        return False

    def _handle_node_event(self, event) -> bool:
        nm = getattr(self.editor, "node_manager", None)
        if not nm:
            return False

        mouse_pos = pygame.mouse.get_pos()
        is_hover = self.rect.collidepoint(mouse_pos)

        if event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 1 and is_hover:
                wx, wy = self.screen_to_world(mouse_pos)
                active = nm.get_active_node()

                if active:
                    handle = self._get_node_handle_at(active, mouse_pos)
                    if handle:
                        self._node_drag_state = "resizing"
                        self._node_drag_handle = handle
                        self._node_original_rect = NodeRect(
                            active.area.x,
                            active.area.y,
                            active.area.w,
                            active.area.h,
                        )
                        return True

                    sw, sh = self._node_screen_size(active.area.w, active.area.h)
                    sx, sy = self._node_to_screen(active.area.x, active.area.y)
                    body = Rect(sx, sy, sw, sh)
                    if body.collidepoint(mouse_pos):
                        self._start_node_drag(mouse_pos, active)
                        return True

                    for node in nm.nodes.values():
                        if node.node_id == active.node_id:
                            continue
                        nsx, nsy = self._node_to_screen(node.area.x, node.area.y)
                        nsw, nsh = self._node_screen_size(node.area.w, node.area.h)
                        if Rect(nsx, nsy, nsw, nsh).collidepoint(mouse_pos):
                            nm.set_active_node(node.node_id)
                            return True

                else:
                    for node in nm.nodes.values():
                        nsx, nsy = self._node_to_screen(node.area.x, node.area.y)
                        nsw, nsh = self._node_screen_size(node.area.w, node.area.h)
                        if Rect(nsx, nsy, nsw, nsh).collidepoint(mouse_pos):
                            nm.set_active_node(node.node_id)
                            return True

                    self.editor.tilemap.capture_history("Add Node")
                    layer = self.editor.tilemap.layer_manager.get_active_layer()
                    layer_name = layer.name if layer else "Default"
                    node = nm.create_default_node(layer_name, node_type=nm.default_node_type)
                    node.area.x = wx - 32
                    node.area.y = wy - 32
                    nm.add_node(node)
                    nm.set_active_node(node.node_id)
                    self._start_node_drag(mouse_pos, node)
                return True

        elif event.type == pygame.MOUSEBUTTONUP:
            if event.button == 1 and self._node_drag_state is not None:
                self._clear_node_drag()
                return True

        elif event.type == pygame.MOUSEMOTION:
            if self._node_drag_state is not None and is_hover:
                if self._node_drag_state == "moving":
                    self._update_node_drag(mouse_pos)
                    return True

                if self._node_drag_state == "resizing":
                    active = nm.get_active_node()
                    if active and self._node_original_rect:
                        orig = self._node_original_rect
                        wx, wy = self._screen_to_world_float(mouse_pos)
                        h = self._node_drag_handle
                        rs = self.editor.tilemap.render_scale

                        if h == "tl":
                            old_r = orig.x + orig.w * rs
                            old_b = orig.y + orig.h * rs
                            nx = int(min(wx, old_r - 8 * rs))
                            ny = int(min(wy, old_b - 8 * rs))
                            active.area.x = nx
                            active.area.y = ny
                            active.area.w = max(8, int((old_r - nx) / rs))
                            active.area.h = max(8, int((old_b - ny) / rs))
                        elif h == "tr":
                            old_b = orig.y + orig.h * rs
                            nw = max(8, int((wx - orig.x) / rs))
                            ny = int(min(wy, old_b - 8 * rs))
                            active.area.w = nw
                            active.area.y = ny
                            active.area.h = max(8, int((old_b - ny) / rs))
                        elif h == "bl":
                            old_r = orig.x + orig.w * rs
                            nx = int(min(wx, old_r - 8 * rs))
                            nh = max(8, int((wy - orig.y) / rs))
                            active.area.x = nx
                            active.area.w = max(8, int((old_r - nx) / rs))
                            active.area.h = nh
                        elif h == "br":
                            active.area.w = max(8, int((wx - orig.x) / rs))
                            active.area.h = max(8, int((wy - orig.y) / rs))
                        elif h == "l":
                            old_r = orig.x + orig.w * rs
                            nx = int(min(wx, old_r - 8 * rs))
                            active.area.x = nx
                            active.area.w = max(8, int((old_r - nx) / rs))
                        elif h == "r":
                            active.area.w = max(8, int((wx - orig.x) / rs))
                        elif h == "t":
                            old_b = orig.y + orig.h * rs
                            ny = int(min(wy, old_b - 8 * rs))
                            active.area.y = ny
                            active.area.h = max(8, int((old_b - ny) / rs))
                        elif h == "b":
                            active.area.h = max(8, int((wy - orig.y) / rs))
                return True

        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                nm.set_active_node(None)
                self._clear_node_drag()
                return True
            if event.key == pygame.K_DELETE or event.key == pygame.K_BACKSPACE:
                active = nm.get_active_node()
                if active:
                    self.editor.tilemap.capture_history("Remove Node")
                    nm.remove_node(active.node_id)
                return True

        return False

    def _draw_move_preview(self, screen):
        """Draw semi-transparent preview of selected content at the move offset position.

        This renders the tiles/objects at their proposed new position WITHOUT
        modifying the actual layer data. The layer is only modified on commit_move().
        """
        if not self.is_moving or not self.move_origin_rect or not self.selection_rect:
            return

        dx, dy = self.move_delta
        if dx == 0 and dy == 0:
            return

        active_layer = self.editor.tilemap.layer_manager.get_active_layer()
        if not active_layer:
            return

        tilemap = self.editor.tilemap
        tile_w, tile_h = self.tile_size
        rs = tilemap.render_scale

        ox1, oy1, ox2, oy2 = self.move_origin_rect

        preview_surf = pygame.Surface((self.rect.width, self.rect.height), pygame.SRCALPHA)

        tileset_map = self._tileset_map()

        if active_layer.layer_type == "tile":
            for gy in range(oy1, oy2 + 1):
                for gx in range(ox1, ox2 + 1):
                    tile = active_layer.get_tile((gx, gy))
                    if not tile:
                        continue

                    ttype = int(tile["ttype"])
                    if ttype not in tileset_map:
                        continue

                    tileset_data = tileset_map[ttype]
                    base_surf = tileset_data.surface
                    variant_id = tile["variant"]
                    sheet_w = base_surf.get_width()
                    sheet_cols = max(1, sheet_w // tile_w)
                    src_x = (variant_id % sheet_cols) * tile_w
                    src_y = (variant_id // sheet_cols) * tile_h
                    src_rect = Rect(src_x, src_y, tile_w, tile_h)

                    flip_h, flip_v = self._tile_flip_flags(tile)
                    if flip_h or flip_v:
                        flipped = self._flipped_tile(base_surf, src_rect, flip_h, flip_v)
                        if flipped is None:
                            continue
                        base_surf = flipped
                        src_rect = Rect(0, 0, tile_w, tile_h)

                    new_gx = gx + dx
                    new_gy = gy + dy
                    dest_rect = self.cell_screen_rect(new_gx, new_gy)
                    dest_rect.move_ip(-self.rect.x, -self.rect.y)

                    if self.zoom_level != 1.0 or rs != 1.0:
                        if dest_rect.w <= 0 or dest_rect.h <= 0:
                            continue
                        if base_surf.get_rect().contains(src_rect):
                            scaled_sub = self._scaled_tile(base_surf, src_rect, dest_rect.size, alpha=160)
                            preview_surf.blit(scaled_sub, dest_rect.topleft)
                    else:
                        if base_surf.get_rect().contains(src_rect):
                            tile_copy = base_surf.subsurface(src_rect).copy()
                            tile_copy.set_alpha(160)
                            preview_surf.blit(tile_copy, dest_rect.topleft)

        elif active_layer.layer_type == "object":
            return

        screen.blit(preview_surf, self.rect.topleft)

    def cycle_active_layer(self, delta: int = 1) -> bool:
        """Cycle the active layer (Tab forward, Shift+Tab back) with notice."""
        manager = getattr(getattr(self.editor, "tilemap", None), "layer_manager", None)
        if manager is None:
            return False
        try:
            count = manager.get_layer_count()
        except Exception:
            return False
        if count < 1:
            return False
        mods = pygame.key.get_mods()
        if mods & pygame.KMOD_SHIFT:
            delta = -delta
        try:
            current = manager.active_layer_idx
        except Exception:
            current = 0
        nxt = (current + delta) % count
        try:
            manager.set_active_layer(nxt)
        except Exception:
            return False
        layer = manager.get_layer(nxt)
        name = getattr(layer, "name", f"Layer {nxt}")
        self.editor.notifications.notify(f"Layer: {name} ({nxt + 1}/{count})")
        return True

    def _get_group_for_tile(self, tile: TypeTile) -> str | None:
        if not hasattr(self.editor, "autotiler"):
            return None

        ttype = tile["ttype"]
        variant = tile["variant"]

        for group in self.editor.autotiler.groups:
            for rule in group.rules:
                if rule.tileset_index == ttype and variant in rule.variant_ids:
                    return group.name
        return None
