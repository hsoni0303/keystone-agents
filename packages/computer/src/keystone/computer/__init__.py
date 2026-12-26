"""An agent's own computer: a browser, a terminal and a screen that keep their state between chats, watched and taken
over by the person. Only agents that ask for a part with `computer:` get it."""

from keystone.computer.computers import Computer, Computers
from keystone.computer.config import ComputerConfig
from keystone.computer.machine import ComputerError, ComputerRefusedError, DockerMachine, Machine
from keystone.computer.pages import PageBrowser
from keystone.computer.ready import ReadyMachine
from keystone.computer.ssh import SshMachine
from keystone.computer.tools import computer_tools

__all__ = ["Computer", "ComputerConfig", "ComputerError", "ComputerRefusedError", "Computers", "DockerMachine",
           "Machine", "PageBrowser", "ReadyMachine", "SshMachine", "computer_tools"]
