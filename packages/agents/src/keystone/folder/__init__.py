"""A folder for each person, that all their agents share: a file keeps who wrote it and where its figures come from."""

from keystone.folder.book import Folder
from keystone.folder.config import FolderConfig
from keystone.folder.kept import FolderError, Kept

__all__ = ["Folder", "FolderConfig", "FolderError", "Kept"]
