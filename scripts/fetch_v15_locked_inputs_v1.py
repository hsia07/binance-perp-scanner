"""Download ONLY preregistered development artifacts; verify ZIPs before extraction."""
import argparse
import json
import os
import shutil
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from v15_integrity_fix1 import require, sha256


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api_get(path, token):
    request=urllib.request.Request("https://api.github.com/"+path,
        headers={"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json",
                 "X-GitHub-Api-Version":"2022-11-28"})
    return urllib.request.build_opener(NoRedirect).open(request,timeout=90)


def check_metadata(actual, expected):
    require(actual["id"]==expected["id"] and actual["name"]==expected["name"], "artifact identity mismatch")
    require(actual["expired"] is False, "artifact expired")
    require(actual["digest"]=="sha256:"+expected["sha256"], "published artifact digest mismatch")
    run=actual["workflow_run"]
    require(run["id"]==expected["run_id"] and run["head_sha"]==expected["head_sha"], "artifact run/head mismatch")


def extract_selected(archive, expected_digest, members, destination):
    require(sha256(archive)==expected_digest, "downloaded ZIP SHA256 mismatch")
    with zipfile.ZipFile(archive) as z:
        names=z.namelist()
        require(len(names)==len(set(names)), "duplicate ZIP members")
        for name,target in members.items():
            require(name in names, f"missing pinned ZIP member: {name}")
            require(PurePosixPath(target).name==target and target not in (".",".."), "unsafe destination")
            info=z.getinfo(name)
            require(not info.is_dir() and info.file_size < 4*1024**3, "invalid/oversize ZIP member")
            require((info.external_attr >> 16) & 0o170000 != 0o120000, "ZIP symlink forbidden")
            # No extractall: unrelated ZIP members and paths are never opened.
            with z.open(info) as source, (Path(destination)/target).open("xb") as dest:
                shutil.copyfileobj(source,dest,1024*1024)


def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--spec",required=True); ap.add_argument("--out",required=True)
    args=ap.parse_args(); spec=json.loads(Path(args.spec).read_text())
    require(spec["status"]=="LOCKED_BEFORE_INPUT_AUDIT" and spec["search_authorized"] is False
            and spec["final_holdout_read"] is False, "invalid download authorization")
    require(spec["repository"]=="hsia07/binance-perp-scanner", "unexpected repository")
    out=Path(args.out); out.mkdir(parents=True,exist_ok=False)
    token=os.environ["GH_TOKEN"]
    provenance=[]
    for artifact in spec["artifacts"]:
        route=f"repos/{spec['repository']}/actions/artifacts/{artifact['id']}"
        with api_get(route,token) as response: metadata=json.load(response)
        check_metadata(metadata,artifact)
        archive=out/f"{artifact['id']}.zip"
        try:
            response=api_get(route+"/zip",token)
        except urllib.error.HTTPError as error:
            if error.code != 302: raise
            location=error.headers["Location"]
            require(urllib.parse.urlparse(location).scheme=="https", "non-HTTPS archive redirect")
            # Never forward the GitHub credential to the archive host.
            response=urllib.request.urlopen(location,timeout=120)
        with response, archive.open("xb") as dest: shutil.copyfileobj(response,dest,1024*1024)
        extract_selected(archive,artifact["sha256"],artifact["members"],out)
        provenance.append({**artifact,"downloaded_zip_sha256":sha256(archive)})
        print(f"VERIFIED_ARTIFACT id={artifact['id']} role={artifact['role']}",flush=True)
    (out/"archive_provenance.json").write_text(json.dumps({"spec_sha256":sha256(args.spec),
        "artifacts":provenance,"final_holdout_read":False},indent=2,sort_keys=True)+"\n")


if __name__=="__main__": main()
