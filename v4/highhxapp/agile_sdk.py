"""Trusted local automation and HTTPS deployment reporting for HIGHHX Agile."""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import re
import ssl
from time import sleep
from urllib.parse import urlsplit


class Agile:
    """Use only from trusted owner processes with local workspace file permissions."""

    def __init__(self, workspace: Path):
        from .project_store import ProjectStore
        root = Path(workspace).expanduser().resolve(strict=True)
        self._store = ProjectStore(root)
        if not self._store.database.is_file():
            raise ValueError('Open Agile in the workspace before using the SDK.')

    def request(self, action: str, **fields):
        """Run the same project operation as the desktop /api/projects route."""
        if not isinstance(action, str) or action in ('note_tasks','import_note_tasks'):
            raise ValueError('Use a ProjectStore operation.')
        return self._store.action(dict(fields,action=action))

    def portfolio(self) -> list[dict]:
        return self.request('portfolio')

    def create_project(self, name: str, description: str = '') -> int:
        return self.request('create', name=name, description=description)['id']

    def project(self, project: int) -> dict:
        return self.request('load', project=project)

    def create_issue(self, project: int, title: str, **fields) -> int:
        return self.request('save_task', project=project, task=dict(fields,title=title))['id']

    def replace_issue(self, project: int, issue: int, revision: int, document: dict) -> int:
        """Supply the full task document. Stale revisions are rejected."""
        return self.request('save_task',project=project,id=issue,task=dict(document,revision=revision))['id']

    def deployments(self, project: int):
        cursor = {}
        while True:
            page = self.request('deployments',project=project,**cursor)
            yield from page['events']
            if not page['more']:
                return
            cursor = {'before':page['events'][-1]['id']}


def report_deployment(origin: str, token: str, *, event: str, environment: str,
                      release: str, result: str, link: str = '', ca_file: str | None = None) -> dict:
    """Deliver one immutable event. Retries reuse its ID and never follow redirects."""
    url = urlsplit(origin)
    if (url.scheme!='https' or not url.hostname or url.username is not None or
            url.path not in ('','/') or url.query or url.fragment or '\\' in origin
            or not origin.isascii() or not origin.isprintable()):
        raise ValueError('Expected a trusted HTTPS server origin.')
    if not re.fullmatch(r'dep_[A-Za-z0-9_-]{43}',token):
        raise ValueError('Invalid deployment key.')
    body = json.dumps(dict(event=event,environment=environment,release=release,
                           result=result,link=link),allow_nan=False).encode()
    if len(body)>32768:
        raise ValueError('Deployment event too large.')
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if ca_file:
        context.load_verify_locations(cafile=ca_file)
    else:
        context.load_default_certs()
    for attempt in range(3):
        client = http.client.HTTPSConnection(url.hostname,url.port or 443,timeout=12,context=context)
        try:
            client.request('POST','/hooks/deployment',body,headers={
                'Content-Type':'application/json','Authorization':'Bearer '+token})
            with client.getresponse() as response:
                if response.status==200:
                    data=json.loads(response.read(1024))
                    if not isinstance(data,dict) or type(data.get('duplicate')) is not bool:
                        raise ValueError('Malformed deployment receipt.')
                    return data
                if response.status not in (429,502,503,504):
                    raise ValueError(f'Deployment rejected (HTTP {response.status}).')
        except ssl.SSLError:
            raise
        except (OSError,http.client.HTTPException):
            if attempt==2:
                raise
        finally:
            client.close()
        if attempt<2:
            sleep(2**attempt)
    raise ConnectionError('Deployment receipt unavailable. Retry with the same event ID.')
