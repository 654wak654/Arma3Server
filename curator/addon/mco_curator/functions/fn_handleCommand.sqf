params ["_rawJson"];
if (!isServer || {_rawJson isEqualTo ""}) exitWith { false };

private _cmd = fromJSON _rawJson;
if !(_cmd isEqualType createHashMap) exitWith { false };

private _op = _cmd getOrDefault ["op", ""];
private _cmdEp = _cmd getOrDefault ["ep", ""];
private _curEp = missionNamespace getVariable ["MCO_CURATOR_OpEpoch", ""];
if (_op != "resync" && { _cmdEp != "" } && { _curEp != "" } && { _cmdEp isNotEqualTo _curEp }) exitWith {
    if (_op == "action") then {
        [_cmd getOrDefault ["action_id", ""], _cmd getOrDefault ["snapshot_id", -1], _cmd getOrDefault ["kind", ""], false, "stale_epoch"] call MCO_CURATOR_SendAudit;
    };
    false
};

private _isHeavy = false;
switch (_op) do {
    case "resync": {
        [true] call MCO_CURATOR_QueueFullScan;
        _isHeavy = true;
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
        private _aKind = _cmd getOrDefault ["kind", ""];
        private _aReact = _cmd getOrDefault ["reaction", ""];
        [_cmd] call mco_curator_fnc_executeAction;
        _isHeavy = !(_aKind == "noop" || { _aKind == "local_react" && { _aReact in ["brace", "stand_to", "relax"] } });
    };

    case "zeus_notice": {
        if !(missionNamespace getVariable ["MCO_CURATOR_ZeusChat", true]) exitWith {};
        private _msg = _cmd getOrDefault ["msg", ""];
        if (_msg == "") exitWith {};
        private _sent = [];
        {
            private _u = getAssignedCuratorUnit _x;
            if (!isNull _u && { isPlayer _u } && { !(_u in _sent) }) then {
                _sent pushBack _u;
                _msg remoteExec ["systemChat", _u];
            };
        } forEach allCurators;
    };
};

_isHeavy
