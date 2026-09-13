"""Download only three preregistered artifacts, verifying exact ZIP digests."""
import argparse
import hashlib
import io
import json
import os
import pathlib
import urllib.request
import zipfile

REPO = 'hsia07/binance-perp-scanner'


def api(path):
    req = urllib.request.Request('https://api.github.com/repos/' + REPO + '/' + path,
        headers={'Authorization': 'Bearer ' + os.environ['GH_TOKEN'], 'Accept': 'application/vnd.github+json'})
    return urllib.request.urlopen(req, timeout=120)


def fetch(aid, expected, dest):
    with api('actions/artifacts/' + str(aid)) as response:
        meta = json.load(response)
    assert meta['id'] == aid and meta['expired'] is False
    assert meta['digest'] == 'sha256:' + expected
    # urllib drops Authorization when redirecting? Use an explicit redirect handler
    # to avoid forwarding the GitHub token to the signed storage URL.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    req = urllib.request.Request('https://api.github.com/repos/' + REPO + '/actions/artifacts/' + str(aid) + '/zip',
        headers={'Authorization': 'Bearer ' + os.environ['GH_TOKEN']})
    try:
        response = urllib.request.build_opener(NoRedirect).open(req, timeout=120)
    except urllib.error.HTTPError as error:
        assert error.code in (301, 302, 303, 307, 308)
        location = error.headers['Location']
        assert location.startswith('https://')
        response = urllib.request.urlopen(location, timeout=120)
    with response:
        raw = response.read()
    assert hashlib.sha256(raw).hexdigest() == expected, 'artifact SHA256 mismatch'
    root = pathlib.Path(dest)
    root.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for info in z.infolist():
            rel = pathlib.PurePosixPath(info.filename)
            assert not rel.is_absolute() and '..' not in rel.parts
            assert not ((info.external_attr >> 16) & 0o170000 == 0o120000), 'symlink rejected'
        z.extractall(root)
    print(json.dumps({'artifact_id': aid, 'sha256': expected, 'destination': dest, 'verified': True}))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--mode', choices=['stage1', 'stress-inputs'], required=True)
    a = p.parse_args()
    s = json.loads(pathlib.Path('research_specs/v15_retired_final_stress_v1.json').read_text())
    if a.mode == 'stage1':
        fetch(s['source']['stage1_artifact_id'], s['source']['stage1_sha256'], 'stage1')
    else:
        fetch(s['threshold_policy']['training_factor_artifact_id'], s['threshold_policy']['training_factor_sha256'], 'factor')
        fetch(s['data']['neutral_artifact_id'], s['data']['neutral_sha256'], 'neutral')
