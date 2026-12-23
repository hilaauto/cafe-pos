"""Nextcloud và Google Drive giả, chạy trong bộ nhớ, đủ để thử app gửi, liệt kê, lấy về, xóa."""
import base64
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit


class State:
    def __init__(self):
        self.dav, self.dirs, self.up, self.drive = {}, {"/remote.php/dav/files/dam/"}, {}, {}
        self.allow, self.revoked, self.full, self.log, self.n = False, False, False, [], 0


def start():
    st = State()

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a): pass

        def out(self, code, body=b"", **h):
            body = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
            self.send_response(code)
            for k, v in h.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def go(self):
            u = urlsplit(self.path)
            p, q = unquote(u.path), {k: v[0] for k, v in parse_qs(u.query).items()}
            data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            st.log.append((self.command, p))
            (self.nc if p.startswith(("/remote.php", "/ocs")) else self.gg)(self.command, p, q, data)

        do_GET = do_PUT = do_POST = do_DELETE = do_PROPFIND = do_MKCOL = do_MOVE = go

        def nc(self, m, p, q, data):
            if self.headers.get("Authorization") != "Basic " + base64.b64encode(b"dam@x.vn:app-pass").decode():
                return self.out(401)
            if p.startswith("/ocs"):
                return self.out(200, {"ocs": {"data": {"id": "dam"}}})
            if st.full and m == "PUT":
                return self.out(507)
            if "/uploads/dam/" in p:
                d, _, name = p.partition("/uploads/dam/")[2].partition("/")
                dest = unquote(urlsplit(self.headers.get("Destination", "")).path)
                if m == "MKCOL" and dest:
                    st.up[d] = {}
                    return self.out(201)
                if m == "PUT" and dest and re.fullmatch(r"\d{5}", name):
                    st.up[d][name] = data
                    return self.out(201)
                if m == "MOVE" and name == ".file":
                    whole = b"".join(v for _, v in sorted(st.up.pop(d).items()))
                    if len(whole) != int(self.headers["OC-Total-Length"]):
                        return self.out(400)
                    st.dav[dest] = whole
                    return self.out(201)
                return self.out(400 if m != "DELETE" else 204)
            if m == "PROPFIND":
                if p not in st.dirs:
                    return self.out(404)
                kids = {k: v for k, v in st.dav.items() if k.startswith(p)} if self.headers.get("Depth") == "1" else {}
                x = f'<d:response><d:href>{p}</d:href><d:propstat><d:prop/></d:propstat></d:response>' + "".join(
                    f"<d:response><d:href>{k}</d:href><d:propstat><d:prop><d:getcontentlength>{len(v)}</d:getcontentlength></d:prop></d:propstat></d:response>" for k, v in kids.items())
                return self.out(207, f'<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">{x}</d:multistatus>'.encode())
            if m == "MKCOL":
                if p in st.dirs:
                    return self.out(405)
                st.dirs.add(p)
                return self.out(201)
            if m == "PUT":
                st.dav[p] = data
                return self.out(201)
            if m == "DELETE":
                return self.out(204 if st.dav.pop(p, None) is not None else 404)
            return self.out(200, st.dav[p]) if p in st.dav else self.out(404)

        def gg(self, m, p, q, data):
            if p == "/device/code":
                f = parse_qs(data.decode())
                if f["client_id"][0] != "ok.apps.googleusercontent.com":
                    return self.out(401, {"error": "invalid_client"})
                assert f["scope"][0].endswith("/drive.file")
                return self.out(200, {"device_code": "DC", "user_code": "ABCD-EFGH", "verification_url": "https://www.google.com/device", "expires_in": 1800})
            if p == "/token":
                f = {k: v[0] for k, v in parse_qs(data.decode()).items()}
                if "device_code" in f:
                    if not st.allow:
                        return self.out(428, {"error": "authorization_pending"})
                    return self.out(200, {"access_token": "AT", "refresh_token": "RT", "scope": "https://www.googleapis.com/auth/drive.file"})
                return self.out(400, {"error": "invalid_grant"}) if st.revoked else self.out(200, {"access_token": "AT"})
            if self.headers.get("Authorization") != "Bearer AT":
                return self.out(401, {})
            if p == "/upload/drive/v3/files" and m == "POST":
                meta = json.loads(data)
                st.n += 1
                st.drive[f"f{st.n}"] = {**meta, "data": None}
                return self.out(200, {}, Location=f"http://{self.headers['Host']}/upload/session/f{st.n}")
            if p.startswith("/upload/session/"):
                i = p.rsplit("/", 1)[1]
                st.drive[i]["data"] = data
                return self.out(200, {"id": i, "size": str(len(data))})
            if p == "/drive/v3/files" and m == "POST":
                st.n += 1
                st.drive[f"d{st.n}"] = json.loads(data)
                return self.out(200, {"id": f"d{st.n}"})
            if p == "/drive/v3/files":
                if "mimeType=" in q["q"]:
                    rows = [{"id": k, "name": v["name"]} for k, v in st.drive.items() if "mimeType" in v]
                else:
                    par = re.match(r"'(\w+)' in parents", q["q"])[1]
                    rows = [{"id": k, "name": v["name"], "size": str(len(v["data"]))} for k, v in st.drive.items() if v.get("data") is not None and par in v["parents"]]
                at = int(q.get("pageToken", 0))        # trang 1 dòng, để thử phần lật trang
                return self.out(200, {"files": rows[at:at + 1]} | ({"nextPageToken": str(at + 1)} if at + 1 < len(rows) else {}))
            i = p.rsplit("/", 1)[1]
            if m == "DELETE":
                st.drive.pop(i)
                return self.out(204)
            return self.out(200, st.drive[i]["data"])

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return st, f"http://127.0.0.1:{srv.server_port}", srv
