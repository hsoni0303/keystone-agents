# The computer an agent works on: a desktop with a browser and a terminal, and `hand.py`, which does what it is asked
# there with the browser (`browser.py`) and the screen (`screen.py`). It has no way to the network but the one keystone
# gives it. Extend it with your own Dockerfile, for more programs: FROM keystone-computer:2
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/browsers PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY install.sh requirements.txt /tmp/image/
RUN BROWSER_USER=agent WORK_USER=work sh /tmp/image/install.sh && rm -rf /tmp/image
COPY hand.py browser.py screen.py link.py place.py dock.tint2rc /opt/keystone/
# compiled once here: the disk is read-only later, and each request to the browser would wait for it
RUN python -m compileall -q -x '/(test|idlelib|lib2to3)/' --invalidation-mode unchecked-hash \
    /usr/local/lib/python3.12 /opt/keystone
USER agent
WORKDIR /home/agent
CMD ["/opt/keystone/venv/bin/python", "-I", "/opt/keystone/hand.py", "serve"]
