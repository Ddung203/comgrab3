"""
comgrab — Windows DirectShow camera enumerator with stable USB location IDs.

Public API:
    enumerate_cameras() -> list[dict]
    get_usb_location(device_path: str) -> str
"""

import ctypes
import ctypes.wintypes as wintypes
import re
import comtypes
import comtypes.automation
from comtypes import GUID, COMMETHOD, HRESULT
from comtypes.automation import VARIANT, BSTR
from comtypes.client import CreateObject
from ctypes import POINTER, byref, c_ulong, c_longlong

# Init COM
comtypes.CoInitialize()

# CLSID & IID
CLSID_SystemDeviceEnum = GUID("{62BE5D10-60EB-11D0-BD3B-00A0C911CE86}")
CLSID_VideoInputDeviceCategory = GUID("{860BB310-5D01-11D0-BD3B-00A0C911CE86}")
IID_ICreateDevEnum = GUID("{29840822-5B84-11D0-BD3B-00A0C911CE86}")
IID_IEnumMoniker = GUID("{00000102-0000-0000-C000-000000000046}")
IID_IMoniker = GUID("{0000000f-0000-0000-C000-000000000046}")
IID_IPropertyBag = GUID("{55272A00-42CB-11CE-8135-00AA004BB851}")


class ICreateDevEnum(comtypes.IUnknown):
    _iid_ = IID_ICreateDevEnum
    _methods_ = [
        COMMETHOD([], HRESULT, "CreateClassEnumerator",
            (["in"], POINTER(GUID), "clsidDeviceClass"),
            (["out"], POINTER(POINTER(comtypes.IUnknown)), "ppEnumMoniker"),
            (["in"], c_ulong, "dwFlags")
        )
    ]


class IPropertyBag(comtypes.IUnknown):
    _iid_ = IID_IPropertyBag
    _methods_ = [
        COMMETHOD([], HRESULT, "Read",
            (["in"], BSTR, "pszPropName"),
            (["out"], POINTER(VARIANT), "pVar"),
            (["in"], POINTER(comtypes.IUnknown), "pErrorLog")
        )
    ]


class IPersist(comtypes.IUnknown):
    _iid_ = GUID("{0000010C-0000-0000-C000-000000000046}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetClassID",
            (["out"], POINTER(GUID), "pClassID")
        )
    ]


class IPersistStream(IPersist):
    _iid_ = GUID("{00000109-0000-0000-C000-000000000046}")
    _methods_ = [
        COMMETHOD([], HRESULT, "IsDirty"),
        COMMETHOD([], HRESULT, "Load",
            (["in"], POINTER(comtypes.IUnknown), "pStm")
        ),
        COMMETHOD([], HRESULT, "Save",
            (["in"], POINTER(comtypes.IUnknown), "pStm"),
            (["in"], c_ulong, "fClearDirty")
        ),
        COMMETHOD([], HRESULT, "GetSizeMax",
            (["out"], POINTER(c_longlong), "pcbSize")
        ),
    ]


class IMoniker(IPersistStream):
    _iid_ = IID_IMoniker
    _methods_ = [
        COMMETHOD([], HRESULT, "BindToObject",
            (["in"], POINTER(comtypes.IUnknown), "pbc"),
            (["in"], POINTER(comtypes.IUnknown), "pmkToLeft"),
            (["in"], POINTER(GUID), "riidResult"),
            (["out"], POINTER(POINTER(comtypes.IUnknown)), "ppvResult")
        ),
        COMMETHOD([], HRESULT, "BindToStorage",
            (["in"], POINTER(comtypes.IUnknown), "pbc"),
            (["in"], POINTER(comtypes.IUnknown), "pmkToLeft"),
            (["in"], POINTER(GUID), "riid"),
            (["out"], POINTER(POINTER(comtypes.IUnknown)), "ppvObj")
        ),
    ]


class IEnumMoniker(comtypes.IUnknown):
    _iid_ = IID_IEnumMoniker
    _methods_ = [
        COMMETHOD([], HRESULT, "Next",
            (["in"], c_ulong, "celt"),
            (["out"], POINTER(POINTER(IMoniker)), "rgelt"),
            (["out"], POINTER(c_ulong), "pceltFetched")
        ),
        COMMETHOD([], HRESULT, "Skip",
            (["in"], c_ulong, "celt")
        ),
        COMMETHOD([], HRESULT, "Reset"),
        COMMETHOD([], HRESULT, "Clone",
            (["out"], POINTER(POINTER(comtypes.IUnknown)), "ppenum")
        ),
    ]


# ---------------------------------------------------------------------------
# CfgMgr32 helpers
# ---------------------------------------------------------------------------

_cfgmgr = ctypes.windll.CfgMgr32
_CM_DRP_LOCATION_INFORMATION = 0x0E
_CM_DRP_LOCATION_PATHS       = 0x24
_CR_SUCCESS                  = 0
_CM_LOCATE_DEVNODE_NORMAL    = 0


def _instance_id_from_device_path(device_path: str) -> str:
    if not device_path or device_path == "N/A":
        return ""
    after_prefix = device_path[4:] if device_path.startswith("\\\\?\\") else device_path
    parts = after_prefix.split("#")
    return "\\".join(parts[:3]).upper() if len(parts) >= 3 else ""


def _cm_get_location(instance_id: str, drp: int) -> str:
    dev_node = wintypes.DWORD()
    cr = _cfgmgr.CM_Locate_DevNodeW(
        ctypes.byref(dev_node),
        instance_id,
        _CM_LOCATE_DEVNODE_NORMAL,
    )
    if cr != _CR_SUCCESS:
        return ""
    buf      = ctypes.create_unicode_buffer(512)
    buf_size = wintypes.ULONG(ctypes.sizeof(buf))
    reg_type = wintypes.ULONG()
    cr = _cfgmgr.CM_Get_DevNode_Registry_PropertyW(
        dev_node,
        drp,
        ctypes.byref(reg_type),
        ctypes.cast(buf, ctypes.c_void_p),
        ctypes.byref(buf_size),
        0,
    )
    return buf.value if cr == _CR_SUCCESS else ""


def get_usb_location(device_path: str) -> str:
    """
    Return stable USB port location for a camera DevicePath.

    Returns e.g. 'PCIROOT(0)#PCI(1400)#USB(0001)#USB(0003)' or
    'Port_#0002.Hub_#0003'. Stable across reboots on the same physical port.
    """
    instance_id = _instance_id_from_device_path(device_path)
    if not instance_id:
        return "N/A"

    parent_id  = re.sub(r"&MI_[0-9A-F]+", "", instance_id, flags=re.IGNORECASE)
    candidates = [instance_id] if parent_id == instance_id else [instance_id, parent_id]

    for iid in candidates:
        loc = _cm_get_location(iid, _CM_DRP_LOCATION_PATHS)
        if loc:
            return loc
        loc = _cm_get_location(iid, _CM_DRP_LOCATION_INFORMATION)
        if loc:
            return loc

    return "N/A"


def enumerate_cameras() -> list:
    """
    Return a list of dicts for every DirectShow video input device:
        {index, name, device_path, location_id}
    """
    dev_enum = CreateObject(CLSID_SystemDeviceEnum, interface=ICreateDevEnum)
    enum_moniker_ptr = dev_enum.CreateClassEnumerator(
        byref(CLSID_VideoInputDeviceCategory), 0
    )
    if not enum_moniker_ptr:
        return []

    enum_moniker = enum_moniker_ptr.QueryInterface(IEnumMoniker)
    index, cameras = 0, []

    while True:
        moniker, fetched = enum_moniker.Next(1)
        if fetched == 0 or not moniker:
            break

        prop_bag_ptr = moniker.BindToStorage(None, None, byref(IPropertyBag._iid_))
        prop_bag = prop_bag_ptr.QueryInterface(IPropertyBag)

        name_var = prop_bag.Read("FriendlyName", None)
        name = name_var.value if hasattr(name_var, "value") else name_var

        try:
            path_var = prop_bag.Read("DevicePath", None)
            device_path = path_var.value if hasattr(path_var, "value") else path_var
        except Exception:
            device_path = "N/A"

        location_id = get_usb_location(device_path)

        cameras.append({
            "index": index,
            "name": name,
            "device_path": device_path,
            "location_id": location_id,
        })
        index += 1

    return cameras


def _cli():
    """Entry point for `comgrab3` command."""
    cams = enumerate_cameras()
    if not cams:
        print("No cameras found.")
        return
    for cam in cams:
        print(f"[{cam['index']}] {cam['name']}")
        print(f"    DevicePath : {cam['device_path']}")
        print(f"    LocationID : {cam['location_id']}")
        print("-" * 60)
    print("\n=== Location ID mapping ===")
    for cam in cams:
        print(f"  cv2 index {cam['index']}  →  {cam['location_id']}")


__all__ = ["enumerate_cameras", "get_usb_location"]
