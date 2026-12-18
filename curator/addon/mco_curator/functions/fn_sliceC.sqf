if (!isServer) exitWith {};

private _players = (call BIS_fnc_listPlayers) select { alive _x && { side group _x == west } };
private _magsTotal = 0;
private _atTotal = 0;
private _medTotal = 0;
{
    _magsTotal = _magsTotal + count (magazines _x);
    if (secondaryWeapon _x != "") then { _atTotal = _atTotal + 1; };
    _medTotal = _medTotal + ({
        private _lx = toLowerANSI _x;
        (_lx find "ace_elastic" == 0)
        || { _lx find "ace_quikclot" == 0 }
        || { _lx find "ace_fielddressing" == 0 }
        || { _lx find "ace_saline" == 0 }
    } count (items _x));
} forEach _players;

private _pCount = (count _players) max 1;
private _magBand = if ((_magsTotal / _pCount) >= 7) then { "full" } else { if ((_magsTotal / _pCount) >= 3.5) then { "mid" } else { "low" } };
private _medBand = if ((_medTotal / _pCount) >= 8) then { "full" } else { if ((_medTotal / _pCount) >= 4) then { "mid" } else { "low" } };
private _atBand = if (_atTotal >= 2) then { "full" } else { if (_atTotal >= 1) then { "mid" } else { "low" } };

private _tasks = [];
private _tIds = missionNamespace getVariable ["MCO_OP_Tasks", []];
if (_tIds isEqualTo [] && { count _players > 0 }) then {
    _tIds = (_players select 0) call BIS_fnc_tasksUnit;
};
{
    private _st = _x call BIS_fnc_taskState;
    private _desc = _x call BIS_fnc_taskDescription;
    private _dest = _x call BIS_fnc_taskDestination;
    private _tDescRaw = _desc param [0, ""];
    private _tTitleRaw = _desc param [1, ""];
    private _tDesc = if (_tDescRaw isEqualType []) then { _tDescRaw param [0, ""] } else { _tDescRaw };
    private _tTitle = if (_tTitleRaw isEqualType []) then { _tTitleRaw param [0, ""] } else { _tTitleRaw };
    private _dp = if (_dest isEqualType [] && { count _dest >= 2 }) then { [round (_dest select 0), round (_dest select 1)] } else { [] };
    _tasks pushBack [_x, _st, _tTitle, _dp, _tDesc];
} forEach _tIds;

private _pkt = createHashMapFromArray [
    ["k", "slice_c"],
    ["t", CBA_missionTime],
    ["fps", round (diag_fps * 10) / 10],
    ["ai", count allUnits],
    ["sun", round (sunOrMoon * 100) / 100],
    ["fog", round (fog * 100) / 100],
    ["rain", round (rain * 100) / 100],
    ["overcast", round (overcast * 100) / 100],
    ["date", date],
    ["sup", createHashMapFromArray [["mags", _magBand], ["at", _atBand], ["med", _medBand], ["raw", [_magsTotal, _atTotal, _medTotal]]]],
    ["tasks", _tasks],
    ["run_id", missionNamespace getVariable ["MCO_OP_RunId", -1]]
];
[_pkt] call mco_curator_fnc_sendPacket;
