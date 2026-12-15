if (!isServer) exitWith {};
if (mco_fetch_draining) exitWith {};

mco_fetch_draining = true;

private _notify = {
    params ["_msg", "_targetOwner"];
    diag_log _msg;
    if (_targetOwner > 0) then {
        [_msg] remoteExec ["systemChat", _targetOwner];
    } else {
        if (hasInterface) then {
            systemChat _msg;
        };
    };
};

private _shortName = {
    params ["_url"];
    private _noQuery = (_url splitString "?") param [0, _url];
    private _parts = _noQuery splitString "/";
    if (_parts isEqualTo []) exitWith { _url };
    _parts select -1
};

while { mco_fetch_queue isNotEqualTo [] } do {
    private _entry = mco_fetch_queue select 0;
    _entry params ["_reqId", "_url", "_args", "_mode", "_ready", "_hasErr", "_owner"];

    if (!_ready) exitWith {};

    mco_fetch_queue deleteAt 0;
    private _name = [_url] call _shortName;

    private _metaRes = "mco_curator" callExtension ["meta", [_reqId]];
    _metaRes params [["_metaStr", "", [""]], ["_rc", -1, [0]]];

    if (_rc == 2) exitWith {
        _entry set [4, false];
        mco_fetch_queue = [_entry] + mco_fetch_queue;
    };

    if (_rc != 0) then {
        "mco_curator" callExtension ["free", [_reqId]];
        [format ["[mco_fetch] ERROR (%1): %2", _name, _metaStr], _owner] call _notify;
    } else {
        private _parts = _metaStr splitString "|";
        private _chunkCnt = parseNumber (_parts param [0, "0"]);
        private _origBytes = parseNumber (_parts param [1, "0"]);
        private _cleanBytes = parseNumber (_parts param [2, "0"]);
        private _elapsedMs = parseNumber (_parts param [3, "0"]);

        private _chunks = [];
        private _readOk = true;
        for "_i" from 0 to (_chunkCnt - 1) do {
            private _cRes = "mco_curator" callExtension ["chunk", [_reqId, _i]];
            if ((_cRes param [1, -1]) != 0) exitWith {
                _readOk = false;
            };
            _chunks pushBack (_cRes param [0, ""]);
        };

        "mco_curator" callExtension ["free", [_reqId]];

        if (!_readOk) then {
            [format ["[mco_fetch] ERROR (%1): Failed reading script chunks.", _name], _owner] call _notify;
        } else {
            private _code = _chunks joinString "";
            if (_code isEqualTo "") then {
                [format ["[mco_fetch] WARNING (%1): Script is empty after comment stripping.", _name], _owner] call _notify;
            } else {
                private _origKb = (round (_origBytes / 102.4)) / 10;
                private _cleanKb = (round (_cleanBytes / 102.4)) / 10;
                [format ["[mco_fetch] Running %1 (%2 KB -> %3 KB, %4 chunks, %5 ms)", _name, _origKb, _cleanKb, _chunkCnt, _elapsedMs], _owner] call _notify;

                private _compiled = compile _code;
                if (_mode isEqualTo "spawn") then {
                    _args spawn _compiled;
                } else {
                    _args call _compiled;
                };
            };
        };
    };
};

mco_fetch_draining = false;
