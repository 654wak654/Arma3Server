params ["_rawJson"];
if (!isServer || {_rawJson isEqualTo ""}) exitWith {};

private _cmd = fromJSON _rawJson;
if !(_cmd isEqualType createHashMap) exitWith {};

private _op = _cmd getOrDefault ["op", ""];
private _cmdEp = _cmd getOrDefault ["ep", ""];
private _curEp = missionNamespace getVariable ["MCO_CURATOR_OpEpoch", ""];
if (_op != "resync" && { _cmdEp != "" } && { _curEp != "" } && { _cmdEp isNotEqualTo _curEp }) exitWith {
    if (_op == "action") then {
        [createHashMapFromArray [
            ["k", "action_audit"],
            ["t", CBA_missionTime],
            ["action_id", _cmd getOrDefault ["action_id", ""]],
            ["snapshot_id", _cmd getOrDefault ["snapshot_id", -1]],
            ["kind", _cmd getOrDefault ["kind", ""]],
            ["ok", false],
            ["reason", "stale_epoch"]
        ]] call mco_curator_fnc_sendPacket;
    };
};

switch (_op) do {
    case "resync": {
        [true] call MCO_CURATOR_QueueFullScan;
    };

    case "los_batch": {
        private _reqId = _cmd getOrDefault ["req_id", ""];
        private _kind = _cmd getOrDefault ["kind", "relay"];
        private _pairs = _cmd getOrDefault ["pairs", []];
        private _q = missionNamespace getVariable ["MCO_CURATOR_WorkQueue", []];
        // Chunk <= 30 pairs per frame (~0.05 ms/chunk)
        for "_i" from 0 to ((count _pairs) - 1) step 30 do {
            private _slice = _pairs select [_i, 30];
            _q pushBack ["scan", ["los", [_reqId, _kind, _slice]]];
        };
        MCO_CURATOR_WorkQueue = _q;
    };

    case "action": {
        [_cmd] call mco_curator_fnc_executeAction;
    };
};
