# Security

## Reporting a problem

Please don't open a public issue. Use **Report a vulnerability** on the repository's *Security* tab, which only the
maintainers can read. Say which version you use, what somebody could do, and the shortest way to see it happen.

Until 1.0, only the newest version gets fixes.

## What counts

Anything that lets one person read or change what belongs to another, act without the approval a project asks for, or
get out of the sandbox. So does text from outside (a page, a mail, a document, another agent) that makes an agent do
one of these.

A model that gives a wrong answer is no security problem; open an issue for that.

## Before you put it on the internet

- `keystone serve` needs a way to sign people in: `server.auth: dev` is for your own machine only.
- Code that agents write belongs in a sandbox, on a machine that holds nothing else of value.

[Running it for real](documentation/deploy.md) has the whole list.
