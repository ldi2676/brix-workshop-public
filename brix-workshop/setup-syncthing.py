"""Configure only a fresh, not-yet-running Workshop Syncthing instance."""
import copy
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

def configure(path):
    path = Path(path)
    tree = ET.parse(path)
    root = tree.getroot()
    gui = root.find("gui")
    if gui is None or not gui.findtext("user") or not gui.findtext("password"):
        raise RuntimeError("Syncthing GUI authentication must be enabled")
    devices = root.findall("device")
    if len(devices) != 1 or not devices[0].get("id"):
        raise RuntimeError("Only a fresh instance may be initialized")
    old = root.findall("folder")
    if any(f.get("id") not in ("default","brix-workshop") for f in old):
        raise RuntimeError("Existing folders: refusing to overwrite")
    if len(old) > 1:
        raise RuntimeError("Unexpected folder count")
    default = root.find("defaults/folder")
    folder = copy.deepcopy(old[0] if old else default) if old or default is not None else ET.Element("folder")
    for entry in old:
        root.remove(entry)
    folder.attrib.update({"id":"brix-workshop","label":"BRIX Workshop","path":"/var/syncthing/workspace","type":"sendreceive"})
    for d in folder.findall("device"):
        folder.remove(d)
    ET.SubElement(folder,"device",{"id":devices[0].get("id")})
    # Retain several older versions when changes arrive from other devices.
    ver=folder.find("versioning")
    if ver is not None:
        folder.remove(ver)
    ver=ET.SubElement(folder,"versioning",{"type":"simple"})
    ET.SubElement(ver,"param",{"key":"keep","val":"5"})
    root.insert(0,folder)
    options=root.find("options")
    if options is None:
        raise RuntimeError("Unexpected Syncthing config schema")
    for n in ("listenAddress","globalAnnounceEnabled","localAnnounceEnabled","relaysEnabled","natEnabled","autoUpgradeIntervalH","urAccepted"):
        for child in options.findall(n):
            options.remove(child)
    for n,v in {
        "listenAddress":"tcp://0.0.0.0:22000",
        "globalAnnounceEnabled":"false","localAnnounceEnabled":"false","relaysEnabled":"false",
        "natEnabled":"false","autoUpgradeIntervalH":"0","urAccepted":"-1",
    }.items():
        ET.SubElement(options,n).text=v
    tmp=path.with_suffix(".workshop-tmp")
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"wb") as f:
        tree.write(f,encoding="utf-8",xml_declaration=True)
    os.replace(tmp,path)

if __name__=="__main__":
    configure(sys.argv[1])
