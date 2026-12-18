"""SunSpec register map: model layouts, encoding, scale factors.

Point order and lengths follow the public SunSpec information models. Addresses are
wire addresses: the marker "SunS" starts at 40000, the first model at 40002.
"""
from __future__ import annotations

from dataclasses import dataclass

from .modbus_tcp import ILLEGAL_DATA_ADDRESS, ModbusError

BASE_ADDRESS = 40000
_MARKER = [0x5375, 0x6E53]
_END = [0xFFFF, 0]

# type -> (registers, value for "not implemented")
_TYPES: dict[str, tuple[int, list[int]]] = {
    "u16": (1, [0xFFFF]),
    "i16": (1, [0x8000]),
    "sf": (1, [0x8000]),
    "enum16": (1, [0xFFFF]),
    "bits16": (1, [0xFFFF]),
    "u32": (2, [0xFFFF, 0xFFFF]),
    "bits32": (2, [0xFFFF, 0xFFFF]),
    "acc32": (2, [0, 0]),
    "acc64": (4, [0, 0, 0, 0]),
    "pad": (1, [0x8000]),
}
_RANGES = {
    "u16": (0, 0xFFFE),
    "enum16": (0, 0xFFFE),
    "bits16": (0, 0xFFFE),
    "i16": (-0x7FFF, 0x7FFF),
    "sf": (-10, 10),
    "u32": (0, 0xFFFFFFFE),
    "bits32": (0, 0xFFFFFFFE),
}


def type_length(kind: str) -> int:
    if kind.startswith("str"):
        return int(kind[3:])
    return _TYPES[kind][0]


def encode(kind: str, value: float | str | None) -> list[int]:
    """Registers of one point; ``None`` = not implemented."""
    if kind.startswith("str"):
        size = 2 * int(kind[3:])
        raw = str(value or "").encode("ascii")
        if len(raw) > size:
            raise ValueError(f"text {value!r} is longer than {size} characters")
        raw = raw.ljust(size, b"\0")
        return [int.from_bytes(raw[i : i + 2], "big") for i in range(0, size, 2)]
    length, missing = _TYPES[kind]
    if value is None:
        return list(missing)
    number = round(float(value))
    if kind.startswith("acc"):
        number %= 1 << (16 * length)
    else:
        low, high = _RANGES[kind]
        if not low <= number <= high:
            raise ValueError(f"{number} does not fit into {kind} ({low}..{high})")
    raw = (number % (1 << (16 * length))).to_bytes(2 * length, "big")
    return [int.from_bytes(raw[i : i + 2], "big") for i in range(0, 2 * length, 2)]


def to_signed(register: int) -> int:
    return register - 0x10000 if register & 0x8000 else register


def _points(text: str) -> tuple[tuple[str, str], ...]:
    return tuple(
        (name, kind) for name, kind in (item.split(":") for item in text.split())
    )


_MODULE = "ID:u16 IDStr:str8 DCA:u16 DCV:u16 DCW:u16 DCWH:acc32 Tms:u32 Tmp:i16 DCSt:enum16 DCEvt:bits32"


def _modules(count: int) -> str:
    return " ".join(
        f"{number}_{item}" for number in range(1, count + 1) for item in _MODULE.split()
    )


def _phases(prefix: str, kind: str) -> str:
    return f"{prefix}:{kind} {prefix}phA:{kind} {prefix}phB:{kind} {prefix}phC:{kind}"


MODELS: dict[int, tuple[tuple[str, str], ...]] = {
    1: _points("Mn:str16 Md:str16 Opt:str8 Vr:str8 SN:str16 DA:u16"),
    103: _points(
        "A:u16 AphA:u16 AphB:u16 AphC:u16 A_SF:sf "
        "PPVphAB:u16 PPVphBC:u16 PPVphCA:u16 PhVphA:u16 PhVphB:u16 PhVphC:u16 V_SF:sf "
        "W:i16 W_SF:sf Hz:u16 Hz_SF:sf VA:i16 VA_SF:sf VAr:i16 VAr_SF:sf PF:i16 PF_SF:sf "
        "WH:acc32 WH_SF:sf DCA:u16 DCA_SF:sf DCV:u16 DCV_SF:sf DCW:i16 DCW_SF:sf "
        "TmpCab:i16 TmpSnk:i16 TmpTrns:i16 TmpOt:i16 Tmp_SF:sf St:enum16 StVnd:enum16 "
        "Evt1:bits32 Evt2:bits32 EvtVnd1:bits32 EvtVnd2:bits32 EvtVnd3:bits32 EvtVnd4:bits32"
    ),
    120: _points(
        "DERTyp:enum16 WRtg:u16 WRtg_SF:sf VARtg:u16 VARtg_SF:sf "
        "VArRtgQ1:i16 VArRtgQ2:i16 VArRtgQ3:i16 VArRtgQ4:i16 VArRtg_SF:sf ARtg:u16 ARtg_SF:sf "
        "PFRtgQ1:i16 PFRtgQ2:i16 PFRtgQ3:i16 PFRtgQ4:i16 PFRtg_SF:sf WHRtg:u16 WHRtg_SF:sf "
        "AhrRtg:u16 AhrRtg_SF:sf MaxChaRte:u16 MaxChaRte_SF:sf MaxDisChaRte:u16 "
        "MaxDisChaRte_SF:sf Pad:pad"
    ),
    121: _points(
        "WMax:u16 VRef:u16 VRefOfs:i16 VMax:u16 VMin:u16 VAMax:u16 "
        "VArMaxQ1:i16 VArMaxQ2:i16 VArMaxQ3:i16 VArMaxQ4:i16 WGra:u16 "
        "PFMinQ1:i16 PFMinQ2:i16 PFMinQ3:i16 PFMinQ4:i16 VArAct:enum16 ClcTotVA:enum16 "
        "MaxRmpRte:u16 ECPNomHz:u16 ConnPh:enum16 WMax_SF:sf VRef_SF:sf VRefOfs_SF:sf "
        "VMinMax_SF:sf VAMax_SF:sf VArMax_SF:sf WGra_SF:sf PFMin_SF:sf MaxRmpRte_SF:sf "
        "ECPNomHz_SF:sf"
    ),
    122: _points(
        "PVConn:bits16 StorConn:bits16 ECPConn:bits16 ActWh:acc64 ActVAh:acc64 "
        "ActVArhQ1:acc64 ActVArhQ2:acc64 ActVArhQ3:acc64 ActVArhQ4:acc64 VArAval:i16 "
        "VArAval_SF:sf WAval:u16 WAval_SF:sf StSetLimMsk:bits32 StActCtl:bits32 TmSrc:str4 "
        "Tms:u32 RtSt:bits16 Ris:u16 Ris_SF:sf"
    ),
    123: _points(
        "Conn_WinTms:u16 Conn_RvrtTms:u16 Conn:enum16 WMaxLimPct:u16 WMaxLimPct_WinTms:u16 "
        "WMaxLimPct_RvrtTms:u16 WMaxLimPct_RmpTms:u16 WMaxLim_Ena:enum16 OutPFSet:i16 "
        "OutPFSet_WinTms:u16 OutPFSet_RvrtTms:u16 OutPFSet_RmpTms:u16 OutPFSet_Ena:enum16 "
        "VArWMaxPct:i16 VArMaxPct:i16 VArAvalPct:i16 VArPct_WinTms:u16 VArPct_RvrtTms:u16 "
        "VArPct_RmpTms:u16 VArPct_Mod:enum16 VArPct_Ena:enum16 WMaxLimPct_SF:sf "
        "OutPFSet_SF:sf VArPct_SF:sf"
    ),
    124: _points(
        "WChaMax:u16 WChaGra:u16 WDisChaGra:u16 StorCtl_Mod:bits16 VAChaMax:u16 MinRsvPct:u16 "
        "ChaState:u16 StorAval:u16 InBatV:u16 ChaSt:enum16 OutWRte:i16 InWRte:i16 "
        "InOutWRte_WinTms:u16 InOutWRte_RvrtTms:u16 InOutWRte_RmpTms:u16 ChaGriSet:enum16 "
        "WChaMax_SF:sf WChaDisChaGra_SF:sf VAChaMax_SF:sf MinRsvPct_SF:sf ChaState_SF:sf "
        "StorAval_SF:sf InBatV_SF:sf InOutWRte_SF:sf"
    ),
    160: _points(
        "DCA_SF:sf DCV_SF:sf DCW_SF:sf DCWH_SF:sf Evt:bits32 N:u16 TmsPer:u16 " + _modules(4)
    ),
    203: _points(
        _phases("A", "i16") + " A_SF:sf PhV:i16 PhVphA:i16 PhVphB:i16 PhVphC:i16 PPV:i16 "
        "PPVphAB:i16 PPVphBC:i16 PPVphCA:i16 V_SF:sf Hz:i16 Hz_SF:sf "
        + _phases("W", "i16") + " W_SF:sf "
        + _phases("VA", "i16") + " VA_SF:sf "
        + _phases("VAR", "i16") + " VAR_SF:sf "
        + _phases("PF", "i16") + " PF_SF:sf "
        + _phases("TotWhExp", "acc32") + " "
        + _phases("TotWhImp", "acc32") + " TotWh_SF:sf "
        + _phases("TotVAhExp", "acc32") + " "
        + _phases("TotVAhImp", "acc32") + " TotVAh_SF:sf "
        + _phases("TotVArhImpQ1", "acc32") + " "
        + _phases("TotVArhImpQ2", "acc32") + " "
        + _phases("TotVArhExpQ3", "acc32") + " "
        + _phases("TotVArhExpQ4", "acc32") + " TotVArh_SF:sf Evt:bits32"
    ),
}


@dataclass(frozen=True)
class PointRef:
    model: int
    name: str


class SunSpecMap:
    """Registers of one SunSpec device with a fixed order of models."""

    def __init__(self, models: tuple[int, ...]) -> None:
        self._registers: list[int] = list(_MARKER)
        self._offsets: dict[PointRef, tuple[int, str]] = {}
        self._refs: dict[int, PointRef] = {}
        for model in models:
            self._append_model(model)
        self._registers += _END

    def _append_model(self, model: int) -> None:
        points = MODELS[model]
        length = sum(type_length(kind) for _name, kind in points)
        self._registers += [model, length]
        for name, kind in points:
            ref = PointRef(model, name)
            offset = len(self._registers)
            self._offsets[ref] = (offset, kind)
            self._registers += encode(kind, None)
            for register in range(offset, len(self._registers)):
                self._refs[register] = ref

    def address(self, model: int, name: str) -> int:
        return BASE_ADDRESS + self._offsets[PointRef(model, name)][0]

    def point_at(self, address: int) -> PointRef | None:
        """Point that covers the register; None for IDs, lengths and gaps."""
        return self._refs.get(address - BASE_ADDRESS)

    def set(self, model: int, values: dict[str, float | str | None]) -> None:
        for name, value in values.items():
            offset, kind = self._offsets[PointRef(model, name)]
            registers = encode(kind, value)
            self._registers[offset : offset + len(registers)] = registers

    def read(self, address: int, count: int) -> list[int]:
        start = address - BASE_ADDRESS
        if start < 0 or start + count > len(self._registers):
            raise ModbusError(ILLEGAL_DATA_ADDRESS, f"registers {address}+{count}")
        return self._registers[start : start + count]
