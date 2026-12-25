"""List the pressure advance (K) values a Bambu Lab printer keeps for its filaments.

Bambu Studio shows these under Calibration, Flow Dynamics, but they live on the printer: Studio asks for them over the
printer's local MQTT connection (extrusion_cali_get). This asks the same way, so the printer and this computer must be
on the same network.

The access code is taken from Bambu Studio's settings if it has connected to the printer before; otherwise give it
with --access-code or BAMBU_ACCESS_CODE (printer screen: Settings, LAN). The IP is found from the printer's broadcast;
under WSL that broadcast usually does not arrive, so give --ip (printer screen: Settings, network).

    python generators/bambu_pa.py --ip 192.168.1.50
    python generators/bambu_pa.py --ip 192.168.1.50 --filament "PETG HF"

With --filament it prints the --pa and --pa-restore options to pass to the generators.
"""
import argparse
import glob
import json
import os
import socket
import ssl
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
CA_PLACES = [
    HERE.parent / "BambuStudio" / "resources" / "cert" / "printer.cer",
    Path("/mnt/c/Program Files/Bambu Studio/resources/cert/printer.cer"),
    Path("C:/Program Files/Bambu Studio/resources/cert/printer.cer"),
    Path("/Applications/BambuStudio.app/Contents/Resources/cert/printer.cer"),
]


def studio_dirs():
    """Folders where Bambu Studio may keep its settings, most likely first."""
    dirs = []
    if os.environ.get("APPDATA"):
        dirs.append(Path(os.environ["APPDATA"]) / "BambuStudio")
    dirs += [Path(p) for p in sorted(glob.glob("/mnt/c/Users/*/AppData/Roaming/BambuStudio"))]
    dirs += [Path.home() / ".config" / "BambuStudio", Path.home() / "Library" / "Application Support" / "BambuStudio"]
    return [d for d in dirs if (d / "BambuStudio.conf").exists()]


def studio_access_codes(studio_dir):
    """Serial number to LAN access code, for every printer Bambu Studio has connected to over the LAN."""
    dirs = [Path(studio_dir)] if studio_dir else studio_dirs()
    for d in dirs:
        text = (d / "BambuStudio.conf").read_text(encoding="utf-8")
        conf, _ = json.JSONDecoder().raw_decode(text)  # the file ends with a checksum line that is not JSON
        codes = {**conf.get("user_access_code", {}), **conf.get("access_code", {})}
        if codes:
            return codes
    return {}


def discover(seconds):
    """Printers that announce themselves on UDP port 2021 within the time given: serial to (ip, model, name)."""
    found = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("", 2021))
    except OSError as e:
        print(f"cannot listen for printers on UDP 2021 ({e}); give --ip", file=sys.stderr)
        return found
    s.settimeout(0.5)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            data, (addr, _) = s.recvfrom(4096)
        except socket.timeout:
            continue
        head = {}
        for line in data.decode("utf-8", "replace").splitlines():
            key, sep, value = line.partition(":")
            if sep:
                head[key.strip().lower()] = value.strip()
        if "usn" in head and "bambulab" in head.get("nt", "") + head.get("st", ""):
            found[head["usn"]] = (head.get("location", addr), head.get("devmodel.bambu.com", "?"),
                                  head.get("devname.bambu.com", ""))
    s.close()
    return found


def tls_context(ca):
    """Trust only Bambu's printer CA, so the access code goes to a printer and not to whatever answers at the IP."""
    if ca is None:
        ca = next((p for p in CA_PLACES if p.exists()), None)
    if ca is None:
        raise SystemExit("cannot find Bambu's printer.cer to check the printer's certificate: give --ca "
                         "(resources/cert/printer.cer of a Bambu Studio install)")
    ctx = ssl.create_default_context(cafile=str(ca))
    ctx.check_hostname = False  # the certificate names the serial number, not the IP; checked after connecting
    # Bambu's first CA ("BBL CA") has no key usage extension, which Python 3.13 and later refuse in strict mode.
    # The chain to Bambu's CA and the serial number are still checked.
    ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return ctx


def certificate_names(sock):
    """The common names in the certificate the other end of a TLS socket showed."""
    return [v for rdn in sock.getpeercert().get("subject", ()) for k, v in rdn if k == "commonName"]


def fetch(ip, serial, code, nozzle, ctx, timeout):
    """Ask the printer for its K table; returns the reply's print object."""
    try:
        import paho.mqtt.client as mqtt
    except ImportError:
        raise SystemExit("this needs paho-mqtt: pip install -r requirements.txt")
    reply, problem = {}, []
    request = {"print": {"command": "extrusion_cali_get", "sequence_id": "1",
                         "filament_id": "", "nozzle_diameter": nozzle}}

    def on_connect(client, userdata, flags, reason, properties):
        if reason.is_failure:
            problem.append(f"the printer refused the connection: {reason} (check the access code)")
            return
        client.subscribe(f"device/{serial}/report")
        client.publish(f"device/{serial}/request", json.dumps(request))

    def on_socket_open(client, userdata, sock):
        # paho calls this after the TLS handshake and before it sends CONNECT, which carries the access code:
        # the code goes out only on a connection to the printer with this serial number
        names = certificate_names(sock)
        if serial not in names:
            sock.close()
            raise SystemExit(f"the printer at {ip} has the certificate of {names}, not of {serial}")

    def on_message(client, userdata, msg):
        try:
            p = json.loads(msg.payload).get("print", {})
        except ValueError:
            return
        if p.get("command") == "extrusion_cali_get":
            reply.update(p)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"truetosize-{os.getpid()}",
                         protocol=mqtt.MQTTv311)
    client.username_pw_set("bblp", code)
    client.tls_set_context(ctx)
    client.on_socket_open, client.on_connect, client.on_message = on_socket_open, on_connect, on_message
    try:
        client.connect(ip, 8883, keepalive=30)
    except (OSError, ssl.SSLError) as e:
        raise SystemExit(f"cannot connect to {ip}:8883: {e}")
    end = time.monotonic() + timeout
    while not reply and not problem and time.monotonic() < end:
        client.loop(0.2)
    client.disconnect()
    if problem:
        raise SystemExit(problem[0])
    if not reply:
        raise SystemExit(f"no answer from the printer within {timeout:g} s. Check the IP and serial number. Recent "
                         "firmware may only answer other programs with Developer Mode on (Settings, LAN)")
    if str(reply.get("result", "")).lower().startswith("fail"):  # printers answer "fail" or "failed"
        reason = reply.get("reason", "")
        hint = ""
        if "verify" in reason:
            hint = (". The firmware only takes commands signed by Bambu's own apps: turn on Developer Mode on the "
                    "printer (in the LAN-only mode settings) and run this again")
        raise SystemExit(f"the printer refused: {reason} (err_code {reply.get('err_code', '?')}){hint}")
    return reply


def rows(reply):
    """The K values in the reply, as Bambu Studio filters them: K from 0 to 10."""
    out = []
    for f in reply.get("filaments", []):
        k = float(f.get("k_value", 0))
        if 0 <= k <= 10:
            out.append({"extruder_id": int(f.get("extruder_id", 0)), "name": f.get("name", ""),
                        "filament_id": f.get("filament_id", ""), "setting_id": f.get("setting_id", ""),
                        "nozzle_id": f.get("nozzle_id", ""),
                        "nozzle_diameter": str(f.get("nozzle_diameter", reply.get("nozzle_diameter", ""))),
                        "k_value": k, "n_coef": float(f.get("n_coef", 0)), "cali_idx": f.get("cali_idx", -1)})
    return sorted(out, key=lambda r: (r["extruder_id"], r["name"].lower()))


def nozzle_name(r, dual):
    # extruder 0 is the main one; on printers with two nozzles that is the right one, as Bambu Studio names it
    return ("right" if r["extruder_id"] == 0 else "left") if dual else "-"


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--ip", help="printer IP; found from its broadcast if left out")
    p.add_argument("--serial", help="printer serial number; needed when more than one printer is known")
    p.add_argument("--access-code", default=os.environ.get("BAMBU_ACCESS_CODE"),
                   help="LAN access code; default BAMBU_ACCESS_CODE, then Bambu Studio's settings")
    p.add_argument("--studio-dir", help="Bambu Studio's settings folder, the one with BambuStudio.conf")
    p.add_argument("--nozzle", default="0.4", help="nozzle diameter of the table to read")
    p.add_argument("--filament", help="print --pa options for the entries whose name contains this")
    p.add_argument("--out", type=Path, default=Path("out/bambu_pa.json"))
    p.add_argument("--ca", type=Path, help="Bambu's printer.cer, to check the printer's certificate")
    p.add_argument("--discover", type=float, default=6.0, help="seconds to listen for the printer's broadcast")
    p.add_argument("--timeout", type=float, default=15.0)
    a = p.parse_args()

    codes = studio_access_codes(a.studio_dir)
    seen = {} if a.ip and a.serial else discover(a.discover)
    serial = a.serial
    if not serial:
        # Anyone on the network can broadcast, so a broadcast may only give the IP of a printer already trusted:
        # one Bambu Studio has a code for. A code typed in goes only to the serial number named with it.
        if a.access_code:
            raise SystemExit("give --serial with --access-code or BAMBU_ACCESS_CODE: the code goes only to that printer")
        candidates = sorted(set(codes) & set(seen)) or sorted(codes)
        if len(candidates) != 1:
            which = ", ".join(f"{s} ({seen[s][1]} {seen[s][2]})".strip() if s in seen else s for s in candidates)
            raise SystemExit(f"give --serial: {'printers known are ' + which if which else 'no printer found'}")
        serial = candidates[0]
    ip = a.ip or (seen.get(serial, (None,))[0])
    if not ip:
        raise SystemExit(f"no broadcast from {serial} arrived: give --ip")
    code = a.access_code or codes.get(serial)
    if not code:
        raise SystemExit(f"Bambu Studio has no access code for {serial}: give --access-code or BAMBU_ACCESS_CODE")

    reply = fetch(ip, serial, code, a.nozzle, tls_context(a.ca), a.timeout)
    table = rows(reply)
    dual = any(r["extruder_id"] == 1 for r in table)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps({"serial": serial, "nozzle_diameter": a.nozzle, "fetched": time.strftime("%Y-%m-%d %H:%M"),
                                 "filaments": table}, indent=1), encoding="utf-8")

    if not table:
        print(f"the printer has no K values for the {a.nozzle} mm nozzle")
    else:
        width = max(len(r["name"]) for r in table)
        print(f"{'nozzle':6}  {'name':{width}}  {'K':>6}  filament  nozzle id")
        for r in table:
            print(f"{nozzle_name(r, dual):6}  {r['name']:{width}}  {r['k_value']:6.3f}  {r['filament_id']:8}  {r['nozzle_id']}")
    print(f"saved to {a.out}")
    if a.filament:
        hits = [r for r in table if a.filament.lower() in r["name"].lower()]
        if not hits:
            raise SystemExit(f"no entry has {a.filament!r} in its name")
        for r in hits:
            print(f"{r['name']} ({nozzle_name(r, dual)}): --pa {r['k_value']:.4f} --pa-restore {r['k_value']:.4f}")


if __name__ == "__main__":
    main()
