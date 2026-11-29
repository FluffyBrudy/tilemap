from pathlib import Path

import pygame
import pytest

from plugins.sprite_animation.models import Animation, AnimationFrame, AnimationLibrary
from plugins.sprite_animation.preview import AnimationPreview
from plugins.sprite_animation.timeline import Timeline
from plugins.sprite_animation.validation import collect_clip_warnings


def test_model_serializes_only_non_default_spans():
    animation = Animation(
        name="mixed",
        frames=[AnimationFrame(0), AnimationFrame(4, span_w=2, span_h=2)],
    )
    frames = animation.to_dict()["frames"]
    assert "span" not in frames[0]
    assert frames[1]["span"] == [2, 2]
    assert Animation.from_dict(animation.to_dict()).frames[1].span_w == 2


def test_model_rejects_invalid_span():
    with pytest.raises(ValueError, match="span"):
        AnimationFrame.from_dict({"variant_id": 0, "span": [2]})
    with pytest.raises(ValueError, match="span"):
        AnimationFrame.from_dict({"variant_id": 0, "span_w": 0})
    with pytest.raises(ValueError, match="span"):
        AnimationFrame.from_dict({"variant_id": 0, "span": [True, 1]})


def test_tanim_export_refuses_span_frames(tmp_path, capsys):
    from plugins.sprite_animation.editor import SpriteAnimationEditor

    class Fake:
        library = AnimationLibrary(
            animations={
                "a": Animation(
                    name="a",
                    frames=[AnimationFrame(0, span_w=2, span_h=2)],
                )
            }
        )

        def _sheet_ref_for_export(self, path):
            return "sheet.png"

    assert (
        SpriteAnimationEditor._write_tanim_file(Fake(), Path(tmp_path) / "x.tanim.json")
        is False
    )
    assert "do not support span" in capsys.readouterr().out


def test_span_preview_timeline_and_validation():
    sheet = pygame.Surface((32, 16), pygame.SRCALPHA)
    sheet.fill((255, 255, 255), (0, 0, 16, 16))
    frame = AnimationFrame(0, span_w=2, span_h=2)
    preview = AnimationPreview(pygame.Rect(0, 0, 160, 160), sheet, (8, 8))
    assert preview._extract_tile(frame.variant_id, frame.span_w, frame.span_h).get_size() == (16, 16)

    timeline = Timeline(pygame.Rect(0, 0, 160, 120), sheet, (8, 8))
    assert timeline._get_thumb(frame.variant_id, frame.span_w, frame.span_h).get_size() == (48, 48)
    assert (0, 2, 2) in timeline._thumb_cache

    warnings = collect_clip_warnings(Animation(name="bad", frames=[AnimationFrame(3, span_w=2)]), 7, 4)
    assert "exceeds the spritesheet grid" in warnings[0]
