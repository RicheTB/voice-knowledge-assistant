"""Configure a daily DeepSeek credential interactively while the local stack is offline."""

import getpass
import importlib.util
import re
import sys
import warnings
from pathlib import Path

spec = importlib.util.spec_from_file_location("local_mvp", Path(__file__).with_name("local_mvp.py"))
local = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local)


def configure(root):
    with local.locked_stack(root):
        config = local.config(root)
        if config["restore_hold"] or (root / "pgdata/postmaster.pid").exists():
            local.fail("offline_root_required")
        path = root / "text-model.json"
        current = local.read_json(path)
        if not isinstance(current, dict) or set(current) != {"model_id", "api_key"}:
            local.fail("invalid_text_configuration")
        if current["model_id"] not in (None, "deepseek-flash", "deepseek-v4-pro"):
            local.fail("unrecognized_model")
        print("当前模型", current["model_id"] or "未选择")
        print("日常密钥已设置" if current["api_key"] else "日常密钥未设置")
        print("设置后，密钥将以明文保存在仅当前用户可读写的文件中", path)
        print("仅使用日常密钥。更换密钥后，已有主题授权可能继续生效。")
        print("1 设置 DeepSeek Flash    2 清除本机模型配置    回车退出")
        choice = input("选择操作：").strip()
        if choice == "1":
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                key = getpass.getpass("日常 DeepSeek API Key（隐藏输入，留空取消）：")
            if not key:
                return
            if not re.fullmatch(r"sk-[A-Za-z0-9_-]{16,256}", key):
                local.fail("invalid_key_format")
            value = {"model_id": "deepseek-flash", "api_key": key}
            prompt = "保存并在下次启动时加载"
        elif choice == "2":
            value = {"model_id": None, "api_key": None}
            prompt = "清除本机密钥和模型选择，保留主题授权记录"
        else:
            return
        if input(prompt + "？输入 YES 确认：") != "YES":
            return
        if local.read_json(path) != current:
            local.fail("configuration_changed")
        local._write_private_bytes(path, local._private_json_bytes(value))
        print("已保存。启动知序后，在「模型与授权」核对主题权限、预算和到期时间。")


if __name__ == "__main__":
    try:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            local.fail("interactive_terminal_required")
        configure(Path.home() / "Library/Application Support/Zhixu/Data")
    except (KeyboardInterrupt, EOFError, getpass.GetPassWarning):
        sys.exit("已结束输入。")
    except local.LocalError as exc:
        if str(exc) in {"migration_activation_durability_unknown", "configuration_changed"}:
            sys.exit("配置保存结果未确认。请重新打开工具核对状态，如有疑问请在启动前重新设置。")
        if str(exc) == "invalid_key_format":
            sys.exit("密钥格式不匹配，请检查是否包含空格或多余文字。")
        sys.exit("请先正常停止知序，再核对工作区状态和配置文件权限。")
    except (OSError, ValueError):
        sys.exit("配置读写失败，请重新打开工具查看当前状态。")
