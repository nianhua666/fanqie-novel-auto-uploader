from __future__ import annotations

from pathlib import Path


def _print_setup_hint() -> None:
    project_root = Path(__file__).resolve().parent
    print("检测到缺少 GUI 依赖，请先在项目目录准备环境。")
    print("执行以下命令：")
    print(f"  cd {project_root}")
    print("  powershell -ExecutionPolicy Bypass -File setup_env.ps1")
    print("然后使用以下命令启动：")
    print("  .\\.venv\\Scripts\\python app.py")


def main_entry() -> int:
    try:
        from fanqie_uploader.gui.main_window import main
    except ModuleNotFoundError as exc:
        if exc.name == "PySide6":
            _print_setup_hint()
            return 1
        raise

    return main()


if __name__ == "__main__":
    raise SystemExit(main_entry())
