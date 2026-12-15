params ["_kind", ["_data", createHashMap]];
if (!isServer) exitWith {};
private _ev = createHashMapFromArray [
    ["t", CBA_missionTime],
    ["e", _kind],
    ["d", _data]
];
private _buf = missionNamespace getVariable ["MCO_CURATOR_Events", []];
if (count _buf >= 256) then {
    _buf deleteAt 0;
};
_buf pushBack _ev;
MCO_CURATOR_Events = _buf;
