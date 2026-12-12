"""Local administration; never start workers or make network requests."""

import argparse
import getpass
import json
import secrets

from .core import Problem, Vault


def initialize_password(vault, prompt=None, *, if_unset=False):
    if vault.get("password"):
        if if_unset:
            return False
        raise Problem("访问密码已设置，请使用网页登录或修改密码", 409)
    prompt = prompt or getpass.getpass
    password = prompt("设置 MediaLink 访问密码（8–200 字符）: ")
    confirmation = prompt("再次输入密码: ")
    if not 8 <= len(password) <= 200 or password != confirmation:
        raise Problem("密码长度不符合要求或两次输入不一致", 422)
    # Import the same hash function used by the HTTP login, without creating an app.
    from .app import password_hash
    salt = secrets.token_hex(16)
    record = json.dumps({"salt": salt, "hash": password_hash(password, salt)})
    try:
        vault.set("password", record, create_only=True)
    except Problem as exc:
        # Another installer may have finished while this one was prompting.
        if if_unset and exc.code == 409 and vault.get("password"):
            return False
        raise
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description="MediaLink 本地管理（不会启动服务或入库任务）")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init-password", help="交互设置首次访问密码")
    init.add_argument("--if-unset", action="store_true", help="已设置密码时直接跳过")
    commands.add_parser("password-status", help="检查访问密码，已设置返回 0，未设置返回 3，出错返回 1")
    commands.add_parser("restore-metadata", help="恢复本地元数据文件")
    args = parser.parse_args(argv)
    if args.command == "restore-metadata":
        from .core import Store
        from .sidecars import restore_local
        print(f"已恢复 {restore_local(Store())} 个本地元数据文件")
        return
    try:
        vault = Vault()
        if args.command == "password-status":
            if not vault.get("password"):
                print("访问密码尚未设置。")
                parser.exit(3)
            print("访问密码已设置。")
            return
        if not initialize_password(vault, if_unset=args.if_unset):
            print("访问密码已设置，跳过初始化。")
            return
    except OSError:
        parser.exit(1, "无法访问凭据存储。\n")
    except (Problem, EOFError, KeyboardInterrupt) as exc:
        parser.exit(1, (exc.message if isinstance(exc, Problem) else "已取消密码初始化") + "\n")
    print("访问密码已设置，请打开 MediaLink 网页登录。")


if __name__ == "__main__":
    main()
