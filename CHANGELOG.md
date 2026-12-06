# Changelog

<!-- towncrier release notes start -->
# tilemap_editor 5.4.1 (2026-12-06)

## Features

- Particle emitter nodes: the Preset picker reads only `data/particles/*.particles.json`, displays the source library, and stores a stable short id plus `_source` metadata on the node. Same-named systems in different libraries no longer collide, and legacy libraries without ids get deterministic ids so node references stay valid across picker and standalone loads.
- Standalone particle editor: opening from a node loads its source library, Save updates the selected entry by id (not just the imported one), and export/reload preserves `_source`.
- Node property editor: internal `_`-prefixed metadata (`_source`, `_hidden`) is preserved but no longer shown as editable properties.
- Particle exchange scratch files (`data/particles/.exchange/*.node.json`) are deleted after a successful Reload, when their node is deleted, and pruned on startup or map load once older than 24 hours. The directory itself is kept, and the node-to-export mapping survives so a still-open standalone editor can save back.

## Changed

- Node sidecars: the legacy `version: 1` load path is gone. Every sidecar is read with v2 semantics (x/y and w/h are map units) and an older or missing `version` logs a warning instead of silently mixing coordinate units.
- Particle preview wrap bounds include `visual_scale`, matching the runtime's displayed edge behavior.
- The legacy field auto-set repair is narrowed to the exact `rect` + `alpha_fade="none"` signature, so a wrapped burst config with `spawn_rate=0` stays silent until explicitly triggered.

# tilemap_editor 5.4.0 (2026-12-02)

## Features

- Sprite Animation Editor: Shift-drag a spritesheet rectangle to author one multi-cell frame. Span crops persist in `.anim.json`, preview at their native size, and letterbox in the timeline.
- Map editor: object animation preview honors `frame_regions` and `frame_span`, matching runtime rendering.
- Sprite Animation Editor: `.tanim` export refuses frames with a span larger than 1×1 instead of silently dropping it; author those as `.anim.json`.
- Level templates: New Level offers Blank, Current setup, and saved setups; Save Current as Template snapshots tilesets, autotile/automap rules, and the full layer stack without placed content. Undo/redo clears when the document changes.
- Image viewer: optional variant-ID overlay and toggle for tilesets and spritesheets.
- Sprite editor: per-document tabs with independent state, an inline quick-open file navigator, and UI overflow fixes.
- Character hitbox: standalone detection hitbox editor over animation clips, with a shape canvas and transactional load/save validation.

# tilemap_editor 5.3.0 (2026-09-22)

## Features

- Tile flip end to end: flip the brush with Shift+H/V, mirror placed selections in place, and keep flips through render, move preview, save, and load.
- Recent maps and reload: reopen recent maps on startup, reload with F5, and track unsaved changes.
- Sprite tools: crop, flip, and probe tiles; collision image paths stay relative so maps stay portable.
- Image copies: duplicate, remove, and cycle copies, with grid snap and seam-exact placement ghosts.
- Particle editor: standalone editor with viewer integration.
- Toolbar and paint upgrades: toolbar layout engine, free pixel mode, and batch tileset import.

## Bug Fixes

- Fixed grid calculation and zoom step behavior.
- Fixed transient keys leaking into particle exports and preset sidecars.

# tilemap_editor 5.2.1 (2026-09-11)

## Bug Fixes

- Fixed installed package missing the `aliases` module: `tilemap-editor` crashed at startup with `ModuleNotFoundError: No module named 'aliases'`. The alias-composer module is now packaged.

# tilemap_editor 5.2.0 (2026-09-11)

## Features

- **Background layer support** — load and display image layers from your map. The first image layer loads automatically as the background, and can place additional layers manually.
- **Object animation** — animate objects on object layers with per-object or shared tileset animation strips. Configure frame count, duration, loop mode, and custom frame order. Objects without animation fall back to their tileset's shared strip automatically.
- **Ordered tile-animation sequences** — play frame sequences across separate spritesheets: pick frames in order from any loaded tileset instead of relying on row stride. Invalid sequences are rejected before saving, so saved maps stay intact. (54-tile-sequences)
- **Alias composer** — author tile-pattern brushes with a standalone composer and palette. Patterns save as `*.alias.json` sidecars per tileset and reload live in the editor.
- **Autotile upgrades** — 4x4/5x5 strips with ownership tracking, hierarchical classification via distance-2 subcases, and template management with hardened asserts.
- **New paint tools** — dice (random) brush, rect fill, line tool, replace-variant, and a marker palette with preview gating.
- **Minimap** — tile-view minimap for navigation.
- **Collision editor** — body-drag, per-tile flip flags, and baked mirror actions.
- **Sprite editor** — recency-ordered paste, auto-trim on content delete, internal tiles preferred over OS paths on paste, plus model/tools/persistence/viewport review fixes.
- **Layer control** — layer toggle and slope flag on marker generation.

## Bug Fixes

- Fixed image-layer metadata round-trip: persists `metadata` alongside `properties` in save/load, guards image handle/rect calls against partial `image_rect`, coerces `custom_frames` to int, centralizes frame-aware object selection, avoids `anim_*` collisions via explicit mapping, and handles `OSError` in image validation. (#999)
- Fixed autotile duplication and event behavior: orphaned subcase leaves are dropped when variant ids change, and corrupted persisted autotile data no longer crashes map load.
- Fixed collision body-drag state corruption on mid-interaction polygon delete and mirror overwriting unselected tiles; marker slope polygons now render correctly at cell boundaries; minimap keeps minimum 1px dimensions.
- Fixed view checkboxes, node keys, pick/fill tools, edit menu, shortcuts, rule ops, themes, filemanager refresh, and ESC scope.
- Fixed modal palette help and exact tileset resolution, plus sprite editor trim/composer/palette issues.


# tilemap_editor 5.0.1 (2026-08-30)

## Bug Fixes

- Padded spritesheet images to tile-multiple dimensions on save to prevent clipped rows/columns in the animation editor. (#1)


# tilemap_editor 5.0.0 (2026-08-25)

## What's New

- **Try maps safely in a sandbox** — open an external map in an isolated workspace, experiment, then export it to your project when ready. Your original project stays untouched if the export has a problem, and images are copied alongside the new map automatically.
- **Drag & drop images into the sprite editor** — drop files from your desktop or copy a file path and paste (`Cmd/Ctrl+V`). New sheets are added next to your current work without overwriting it, and you can undo. Works with filenames that have spaces and with shared network drives on Windows.
- **Smarter sprite sheets** — sheets stack neatly (stack vertically or horizontally), filenames sort naturally (`s1, s2, s10` not `s1, s10, s2`), and the canvas grows automatically when you paste outside it. Move, select, and add text directly on the canvas.
- **Cleaner animation editing** — smoother zoom/pan gestures and clearer controls for frame size (`px` or `cells`).
- **Organize tilesets** — group tilesets into folders, keep missing images as placeholders so your map doesn't scramble, and pick the draw order with y-sort.

## Fixes & Polish

- Saving is now safer — the editor checks for problems before writing and keeps your project intact if something fails.
- Sprite editor feels smoother: canvas sizing, undo/redo, and switching tools no longer conflict with typing.
- Better look and feel: updated themes, tidier toolbars, and a draggable splitter between panels.

## Breaking Changes

- No intentional breaking changes yet — file format and workflow stay compatible with `4.x`. Any required migration steps will be listed here before `5.0.0` ships.

## Upgrading from 4.x

- Just update — no steps needed yet. If you use maps with missing tilesets, they now stay in place as placeholders instead of shifting other tiles.

# tilemap_editor 4.4.0 (2026-08-19)

## Features

- Property editor: added a remove button for individual properties and object-level property support. Right-clicking a map object, tileset image, or tree row now opens the property editor through a context dispatch system, and object properties can be edited on the placed object directly. (context-property-editor)

## Bug Fixes

- Object picking on object layers now hits the visually topmost overlapping object: right-click property open and left-click variant select test objects in reverse draw order. (object-pick-order)

# tilemap_editor 4.3.9 (2026-08-04)

## Bug Fixes

- Fixed tileset collision editor tile picking when the tileset is centered in the selector: mouse clicks now map to the correct tile after the centering offset is applied.
- Fixed region selector coordinate conversion (screen↔image) to account for the centered image when it is smaller than the viewport, so drawing, selection, and drag operations stay aligned.

# tilemap_editor 4.3.8 (2026-08-04)

## Features

- Sprite editor: two-row grouped toolbar, natural filename sorting on multi-sheet loads, and a Stack V/H toggle for vertical or horizontal sheet stacking. 
- Rewrote the sprite editor around a command stack with single-canvas undo memory: shared clipboard with relative-tile pasting that survives scale/grid changes, drag-move and rubber-band selection that can expand the canvas, object-selection undo restore, and a pure camera with cursor-anchored zoom. (sprite-editor-v2)

## Bug Fixes

- Fixed sprite editor undo history corruption from shared region references, viewport cache staleness after region edits, coordinate errors after loading new sheets, index lookup failures with negative-origin canvases, and canvas expansion failures for negative cell coordinates
- Fixed sprite editor paste landing in wrong cells after a scale or grid-size change (clipboard now stores relative tile offsets), paste/cut double-clipboard split-brain, paste preview lacking pixel ghost, and moves/pastes past the canvas edge now expanding the canvas. (sprite-editor-paste-fixes)
- Fixed sprite editor theming and camera gestures: the canvas, header bar, grid lines, and overlays now use theme colors/fonts instead of hardcoded dark values (canvas no longer stays black on light themes), the canvas header no longer covers the sheet's top rows, and mouse wheel zoom/pan work again with the same 30px/1.12x behavior as the old editor. (sprite-editor-theme-wheel)


## [4.3.7] - 2026-07-30

### Bug Fixes

- Replaced buggy auto-resize system with explicit offset + size model for widget positioning

## [4.3.6] - 2026-07-26

### Features

- Added tileset properties completion
- Updated README with credits and Python version info

### Bug Fixes

- Fixed UX bugs and node prescale problem

## [4.3.4] - 2026-07-24

### Features

- Added y-sort option for tile rendering order

### Changed

- Restructured codebase with enhanced UI components and preference persistence
- Improved shape editor UX with theme integration and viewport centering

## [4.3.1] - 2026-07-17

### Bug Fixes

- Fixed create folder blocker in file manager
- Adjusted input field inner size

## [4.3.0] - 2026-07-16

### Changed

- Refactored toolbar and tool system with ToolManager/ToolKind central state
- Replaced editor boolean flags with centralized ToolManager mutual exclusion
- CLI `--theme` support

### Added

- Icon-only compact toolbar (28px) with separator bars and tooltips

### Bug Fixes

- Fixed node and object render_scale bugs (selection rect, move offset, hit-test)

## [4.2.0] - 2026-07-15

### Features

- Separated autotile group from layer tile data
- Added global ID system for tiles
- Re-added autotile early-out optimization
- Added auto-detect group from variant

## [4.1.0] - 2026-07-13

### Features

- Added .tmx file open/save support with TMX-to-dict converter

### Bug Fixes

- Fixed alignment of tmx converter with parser fixes (mask, props, gid count)

### Misc

- Formatted code and applied unsafe fixes with ruff

## [4.0.0] - 2026-07-11

### Changed

- Refactored widget theme system with dynamic COLORS proxy, SHAPE, FONTS, SPACING
- Applied theme from settings.json with custom theme loading support
- Added theme-aware WidgetBase with box model (padding, border, content_rect)

### Added

- CLI `--theme` argument accepting name or path to .json file

### Bug Fixes

- Fixed tile grid issues and serialization
- Improved node ui/ux with ctrl/cmd+shift+n toggle for node manager
- Improved particle rendering
- Temporarily disabled autotile propagation on collision paint

## [3.3.8] - 2026-07-01

### Bug Fixes

- Replaced smoothscale with scale for broader compatibility
- Fixed fallback to scale when smoothscale fails on non-32bit surfaces
- Replaced unicode characters with SVG icons for frame nav and onion skin

## [3.3.4] - 2026-06-17

### Features

- Enhanced sprite editor with cut/copy/paste functionality
- Added checkbox widget for UI controls

### Documentation

- Added documentation for tilemap-editor (setup, project structure, architecture, usage)

## [3.3.3] - 2026-06-10

### Features

- Added particle system with 66 presets across 11 categories
- Added particle system editor integration with config dialog
- Added particle preview in TileGrid

### Bug Fixes

- Fixed propagation of negative grid offsets
- Fixed zero animation frame_stride guard
- Fixed preset dropdown refresh on node switch
- Fixed particle preview reset on config save

### Misc

- Added 'synchronize' type to PR agent workflow triggers

## [3.2.10] - 2026-06-07

### Bug Fixes

- Fixed tab click offset ignoring scroll_x

### Added

- Hover-only arrow buttons for tab navigation

## [3.2.9] - 2026-06-07

### Bug Fixes

- Fixed stride normalization — removed % stride normalization, auto-compute stride
- Fixed dialog UI overlap

## [3.2.8] - 2026-06-07

### Features

- Added node system with NodeManager, NodeSelector, NodeEditor, and TileGrid overlay
- Added lenient tileset loading with warn dialog instead of reject on size mismatch

### Bug Fixes

- Fixed layer rename text not visible during editing
- Fixed object layer position offset from render_scale
- Fixed capsule move icon and animation preview grid_offset
- Fixed layer rename Cmd+Backspace interaction

## [3.2.4] - 2026-06-04

### Features

- Added copy/paste collision shapes with toast feedback and painted tiles focus mode
- Added sprite editor integration with flip ghosting fix, tileset zoom, autotiler import fix
- Added auto-expand spritesheet canvas on paste overflow
- Added editable name field in character collision editor
- Added renaming support in character collision
- Added animation library loading and tool state management
- Added auto-propagation of collision shapes to auto-tile variant groups on save

### Bug Fixes

- Fixed animation rename shortcuts, path resolution, file input overflow, and dual-focus metadata fields
- Fixed sprite editor multi-row paste flattening and missing tile-size arg
- Fixed dynamic grid span
- Fixed L shortcut conflict with name input

### Misc

- Added unit tests

## [3.1.6] - 2026-05-21

### Bug Fixes

- Fixed NameError in save_map
- Fixed asymmetry in load path resolution
- Fixed path resolution in init

### Added

- Added render_scale to map properties with dialog UI and TileGrid support
- Added auto-creation of data directory on init

## [3.1.0] - 2026-05-18

### Features

- Added Godot-inspired physics layer (radio) + mask (checkbox) bit selector (16 layers)
- Added collision layer sidebar overlay with toggle/close/dim
- Added object tileset collision editor with region support
- Added reusable text input system with cursor, selection, and shortcuts
- Added project initialization, asset management, and data structure improvements
- Added theme support
- Added collision mask support
- Implemented event priority system and modal overlays in autotiler

### Changed

- Improved file manager path handling and directory initialization
- Improved tileset collision help panel and macOS HiDPI support
