params [["_grps", []], ["_sweepId", 0], ["_isFinal", false]];
if (!isServer) exitWith {};

private _west = (call BIS_fnc_listPlayers) select { alive _x && { side group _x == west } };
private _arr = [];

{
    private _row = [_x, false, _west, true] call mco_curator_fnc_serializeGroup;
    if (!isNil "_row") then { _arr pushBack _row; };
} forEach _grps;

[createHashMapFromArray [
    ["k", "slice_b"],
    ["t", CBA_missionTime],
    ["sw", _sweepId],
    ["fin", _isFinal],
    ["g", _arr]
]] call mco_curator_fnc_sendPacket;
