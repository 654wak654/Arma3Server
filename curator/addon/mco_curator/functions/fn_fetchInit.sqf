if (!isServer) exitWith {};
if (!isNil "mco_fetch_ehId") exitWith {};

mco_fetch_queue = [];
mco_fetch_draining = false;

mco_fetch_notify = {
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

mco_fetch_ehId = addMissionEventHandler ["ExtensionCallback", {
    params ["_name", "_function", "_data"];
    if (_name isNotEqualTo "mco_curator") exitWith {};
    if !(_function in ["fetch_done", "fetch_error"]) exitWith {};

    private _idx = mco_fetch_queue findIf { (_x select 0) isEqualTo _data };
    if (_idx != -1) then {
        private _entry = mco_fetch_queue select _idx;
        _entry set [4, true];
        _entry set [5, _function isEqualTo "fetch_error"];
    };

    [] call mco_fnc_fetchDrain;
}];
