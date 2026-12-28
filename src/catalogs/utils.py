from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException

from src.catalogs.config import UCATALOGS_DIR
from src.catalogs.schemas import File
from src.users.schemas import User


def invalid(message: str = "Недопустимый путь") -> HTTPException:
    return HTTPException(400, message)


def validate_name(name: str | None) -> str:
    if (not name or name in {".", ".."} or len(name.encode("utf-8")) > 255
            or any(c in name for c in "/\\:") or any(ord(c) < 32 or ord(c) == 127 for c in name)):
        raise invalid("Недопустимое имя файла или каталога")
    return name


def create_directory() -> Path:
    directory = UCATALOGS_DIR / uuid4().hex
    directory.mkdir(mode=0o700, parents=True)
    return directory


def user_root(user: User) -> Path:
    validate_name(user.directory)
    root = UCATALOGS_DIR / user.directory
    if root.is_symlink() or not root.is_dir():
        raise HTTPException(404, "Каталог пользователя отсутствует")
    return root


def catalog_path(user: User, path: str) -> Path:
    root = user_root(user)
    if path == "/":
        return root
    if len(path.encode("utf-8")) > 517 or len(path.split("/")) > 32:
        raise invalid()
    current = root
    for part in path.split("/"):
        validate_name(part)
        candidate = current / part
        if candidate.exists() and current.is_dir():
            actual_names = {entry.name for entry in current.iterdir()}
            if part not in actual_names:
                raise invalid("Регистр имени каталога не совпадает")
        current = candidate
        if current.is_symlink():
            raise invalid()
    if not current.resolve().is_relative_to(root.resolve()):
        raise invalid()
    return current


def folder_key(path: Path) -> str:
    return path.relative_to(UCATALOGS_DIR).as_posix()


def display_path(root: Path, path: Path) -> str:
    return "/" if root == path else path.relative_to(root).as_posix()


def ensure_dir(path: Path) -> Path:
    if not path.is_dir() or path.is_symlink():
        raise HTTPException(404, "Каталог не найден")
    return path


def file_path(user: User, file: File) -> Path:
    root = user_root(user)
    key = Path(file.path)
    if not key.parts or key.parts[0] != user.directory:
        raise HTTPException(409, "Некорректная запись файла")
    parent = catalog_path(user, "/".join(key.parts[1:]) or "/")
    validate_name(file.server_filename)
    path = parent / file.server_filename
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        raise HTTPException(404, "Файл не найден")
    return path
