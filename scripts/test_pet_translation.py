"""开发辅助：验证「翻译完成 → 宠物视觉反应」联动（不联网、不发声）。

朗读逻辑已移到应用级 ``app.voice``，由主程序负责；本脚本只验证宠物自身的反应。
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6 import QtWidgets  # noqa: E402

from app.config import Config  # noqa: E402
from app.pet import behavior as pet_behavior  # noqa: E402
from app.pet.manager import PetManager  # noqa: E402


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="snaptrans_pet_link_"))
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    config = Config(path=tmp / "config.json")
    config.set("pet.enabled", True)
    config.set("pet.translate_reaction", True)
    config.save()

    manager = PetManager(
        app,
        config,
        None,
        open_settings=lambda: None,
        quit_app=app.quit,
        notify=lambda *args: None,
    )
    window = manager.window
    if window is None:
        print("[PET_LINK_TEST_FAIL] window not created")
        return 1
    window.show()
    app.processEvents()

    results: dict[str, bool] = {}

    # 1) 普通翻译完成 -> 开心反应 + 气泡
    manager.on_translation_done("这是翻译完成后的第一段示例译文。", "zh-CN")
    app.processEvents()
    results["reaction_happy"] = manager.behavior.state == pet_behavior.HAPPY
    results["reaction_bubble"] = window._bubble.isVisible()  # noqa: SLF001
    results["last_translation_stored"] = manager._last_translation is not None  # noqa: SLF001

    # 2) 关闭翻译反应 -> 不进入 HAPPY
    config.set("pet.translate_reaction", False)
    window._bubble.hide_now()  # noqa: SLF001
    manager.behavior.state_until = 0.0
    manager.behavior.update()
    app.processEvents()
    state_before = manager.behavior.state
    manager.on_translation_done("不会触发反应的译文。", "zh-CN")
    app.processEvents()
    results["reaction_disabled"] = (
        state_before != pet_behavior.HAPPY
        and manager.behavior.state != pet_behavior.HAPPY
    )

    # 3) 睡眠中收到翻译 -> 醒来
    manager.behavior.state = pet_behavior.SLEEP
    manager.behavior.last_interaction = time.monotonic() - 10_000
    config.set("pet.translate_reaction", True)
    manager.on_translation_done("叫醒宠物的译文。", "zh-CN")
    app.processEvents()
    results["wake_on_translation"] = manager.behavior.state in (
        pet_behavior.WAKE,
        pet_behavior.HAPPY,
    )

    for name, ok in results.items():
        print(f"[{'OK' if ok else 'FAIL'}] {name}")
    success = all(results.values())
    print("PET_TRANSLATION_LINK_PASS" if success else "PET_TRANSLATION_LINK_FAIL")
    manager.shutdown()
    app.quit()
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
