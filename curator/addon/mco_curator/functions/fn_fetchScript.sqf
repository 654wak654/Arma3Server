private _owner = remoteExecutedOwner;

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

if (!isServer) exitWith {
    ["[mco_fetch] Run on SERVER EXEC (not Local).", _owner] call _notify;
    false
};

[] call mco_fnc_fetchInit;

private _ver = ("mco_curator" callExtension ["version", []]) param [0, ""];
if (_ver isEqualTo "") exitWith {
    ["[mco_fetch] ERROR: Native extension mco_curator_x64 (.dll/.so) is not loaded.", _owner] call _notify;
    false
};

private _isHttpUrl = {
    params ["_val"];
    if !(_val isEqualType "") exitWith { false };
    private _low = toLower (_val select [0, 8]);
    (_low select [0, 7]) isEqualTo "http://" || { _low isEqualTo "https://" }
};

private _requests = [];
if (_this isEqualType "") then {
    _requests pushBack [_this, [], "call"];
} else {
    if (_this isEqualType [] && { _this isNotEqualTo [] }) then {
        private _allUrls = (_this findIf { !([_x] call _isHttpUrl) }) == -1;
        if (_allUrls) then {
            {
                _requests pushBack [_x, [], "call"];
            } forEach _this;
        } else {
            _this params [
                ["_url", "", [""]],
                ["_args", []],
                ["_mode", "call", [""]]
            ];
            if (_url isNotEqualTo "") then {
                _requests pushBack [_url, _args, toLower _mode];
            };
        };
    };
};

if (_requests isEqualTo []) exitWith {
    ["[mco_fetch] ERROR: Expected URL string, [url, args, mode], or [url1, url2, ...].", _owner] call _notify;
    false
};

private _ok = true;
{
    _x params ["_url", "_args", "_mode"];
    if (_mode isNotEqualTo "call" && { _mode isNotEqualTo "spawn" }) then {
        _mode = "call";
    };

    private _res = "mco_curator" callExtension ["fetch", [_url]];
    _res params [["_out", "", [""]], ["_rc", -1, [0]]];

    if (_rc != 0) exitWith {
        [format ["[mco_fetch] ERROR (%1): %2", _url, _out], _owner] call _notify;
        _ok = false;
    };

    mco_fetch_queue pushBack [_out, _url, _args, _mode, false, false, _owner, diag_tickTime];
} forEach _requests;

if (mco_fetch_queue isNotEqualTo [] && { isNil "mco_fetch_watchdog" || { scriptDone mco_fetch_watchdog } }) then {
    mco_fetch_watchdog = [] spawn {
        while { mco_fetch_queue isNotEqualTo [] } do {
            uiSleep 0.5;
            if (mco_fetch_queue isEqualTo []) exitWith {};
            private _head = mco_fetch_queue select 0;
            if !(_head select 4) then {
                private _reqId = _head select 0;
                private _poll = "mco_curator" callExtension ["meta", [_reqId]];
                private _rc = _poll param [1, -1];
                if (_rc != 2) then {
                    _head set [4, true];
                    _head set [5, _rc != 0];
                    [] call mco_fnc_fetchDrain;
                };
            };
        };
    };
};

_ok
