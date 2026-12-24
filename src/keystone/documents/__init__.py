"""Reading files people give an agent: PDF, Word, Excel, CSV, PowerPoint and text, as passages and tables."""

from keystone.documents.building import READERS
from keystone.documents.config import FilesConfig, ReadLimits
from keystone.documents.model import Document, DocumentError, Passage, Table, unseen
from keystone.documents.readers import ENDINGS
from keystone.documents.store import Attachment, AttachmentError, Attachments
from keystone.documents.worker import read_file

__all__ = ["ENDINGS", "READERS", "Attachment", "AttachmentError", "Attachments", "Document",
           "DocumentError", "FilesConfig", "Passage", "ReadLimits", "Table", "read_file", "unseen"]
