params ["_rawJson"];
if (!isServer || {_rawJson isEqualTo ""}) exitWith {};

private _cmd = fromJSON _rawJson;
if !(_cmd isEqualType createHashMap) exitWith {};

private _op = _cmd getOrDefault ["op", ""];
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
