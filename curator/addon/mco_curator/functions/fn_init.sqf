if (!isServer) exitWith {};
if (!isNil "MCO_CURATOR_INIT_DONE") exitWith {};
MCO_CURATOR_INIT_DONE = true;

MCO_CURATOR_Meta = createHashMapFromArray [
    ["nextGid", 1],
    ["roster", createHashMap],
    ["ambientSpawns", 0],
    ["opStartTime", CBA_missionTime],
    ["runId", missionNamespace getVariable ["MCO_OP_RunId", -1]]
];
MCO_CURATOR_Events = [];
MCO_CURATOR_WorkQueue = [];
MCO_CURATOR_ShotThrottle = createHashMap;
MCO_CURATOR_LastBlast = [[0, 0, 0], -99];
MCO_CURATOR_LastRunId = missionNamespace getVariable ["MCO_OP_RunId", -1];
MCO_CURATOR_SweepId = 0;
MCO_CURATOR_NextSliceA = CBA_missionTime + 6;
MCO_CURATOR_NextSliceB = CBA_missionTime + 12;
MCO_CURATOR_NextSliceC = CBA_missionTime + 20;
MCO_CURATOR_NextEventFlush = CBA_missionTime + 2;
MCO_CURATOR_ActiveSliceB = [];
MCO_CURATOR_ActiveSweepId = 0;

// Helper: Queue chunked explosion observer LOS sweep (3.5 km ground, 6 km air)
MCO_CURATOR_QueueBlastLos = {
    params ["_blastId", "_blastPosASL"];
    private _pairs = [];
    {
        private _sd = side _x;
        if !(_sd in [east, independent]) then { continue };
        private _alive = (units _x) select { alive _x };
        if (_alive isEqualTo []) then { continue };
        private _ldr = leader _x;
        private _v = vehicle _ldr;
        private _isAir = (_v isKindOf "Air");
        private _maxDist = if (_isAir) then { 6000 } else { 3500 };
        private _d = _ldr distance2D _blastPosASL;
        if (_d <= _maxDist) then {
            private _gid = [_x, false] call mco_curator_fnc_assignGid;
            private _eye = eyePos _ldr;
            _pairs pushBack [_gid, _eye, _blastPosASL vectorAdd [0, 0, 2]];
        };
    } forEach allGroups;

    if !(_pairs isEqualTo []) then {
        private _q = MCO_CURATOR_WorkQueue;
        for "_i" from 0 to ((count _pairs) - 1) step 30 do {
            _q pushBack ["scan", ["los", [_blastId, "blast", _pairs select [_i, 30]]]];
        };
    };
};

// Helper: Queue chunked mission delta scan (used on op start, runId change, or resync)
MCO_CURATOR_QueueFullScan = {
    params [["_isResync", false]];
    private _q = MCO_CURATOR_WorkQueue;
    _q pushBack ["scan", ["meta", _isResync]];

    private _grps = allGroups select {
        (side _x in [east, independent, civilian]) && { ({ alive _x } count units _x) > 0 }
    };
    for "_i" from 0 to ((count _grps) - 1) step 5 do {
        _q pushBack ["scan", ["groups", _grps select [_i, 5]]];
    };

    private _assets = vehicles select {
        alive _x && { !(_x isKindOf "WeaponHolder") } && { !(_x isKindOf "ThingEffect") }
    };
    for "_i" from 0 to ((count _assets) - 1) step 25 do {
        _q pushBack ["scan", ["assets", _assets select [_i, 25]]];
    };

    // Pre-compute pairwise SR ridge LOS between distinct enemy group clusters (<= 3 km apart)
    private _ePts = [];
    {
        if (side _x in [east, independent]) then {
            private _ldr = leader _x;
            if (!isNull _ldr && {alive _ldr}) then {
                private _gid = [_x, true] call mco_curator_fnc_assignGid;
                private _p = getPosASL _ldr;
                // Deduplicate points within 150m to keep pairwise count bounded
                if ((_ePts findIf { (_x select 1) distance2D _p < 150 }) < 0) then {
                    _ePts pushBack [_gid, _p vectorAdd [0, 0, 2]];
                };
            };
        };
    } forEach _grps;

    private _losPairs = [];
    private _nPts = count _ePts;
    for "_i" from 0 to (_nPts - 2) do {
        (_ePts select _i) params ["_g1", "_p1"];
        for "_j" from (_i + 1) to (_nPts - 1) do {
            (_ePts select _j) params ["_g2", "_p2"];
            if ((_p1 distance2D _p2) <= 3000) then {
                _losPairs pushBack [format ["%1_%2", _g1, _g2], _p1, _p2];
            };
        };
    };
    for "_i" from 0 to ((count _losPairs) - 1) step 30 do {
        _q pushBack ["scan", ["los", ["static_sr", "static_sr", _losPairs select [_i, 30]]]];
    };

    _q pushBack ["scan", ["done", _isResync]];
};

// 1. EntityKilled MEH (unit deaths, civ kills, vehicle/objective destructions)
addMissionEventHandler ["EntityKilled", {
    params ["_unit", "_killer", "_instigator"];
    if (isNull _unit) exitWith {};
    private _pos = getPosASL _unit;
    private _realKiller = if (!isNull _instigator) then { _instigator } else { _killer };
    private _kSide = if (!isNull _realKiller) then { str (side group _realKiller) } else { "UNKNOWN" };
    private _kPlayer = isPlayer _realKiller;

    if (_unit isKindOf "CAManBase") then {
        private _g = group _unit;
        private _gid = _g getVariable ["mco_curator_gid", -1];
        private _uSide = str (side _g);
        private _isCiv = (_uSide == "CIV");
        private _aceInst = _unit getVariable ["ace_medical_lastInstigator", objNull];
        if (!isNull _aceInst) then {
            _kPlayer = isPlayer _aceInst;
            _kSide = str (side group _aceInst);
        };
        [if (_isCiv) then { "civ_killed" } else { "unit_killed" }, createHashMapFromArray [
            ["gid", _gid],
            ["side", _uSide],
            ["player", isPlayer _unit],
            ["name", name _unit],
            ["k_side", _kSide],
            ["k_player", _kPlayer],
            ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
        ]] call mco_curator_fnc_enqueueEvent;
    } else {
        if ((_unit isKindOf "AllVehicles") || { _unit isKindOf "Building" } || { _unit in (missionNamespace getVariable ["MCO_OP_Objects", []]) }) then {
            // Coalesce blasts within 1.5s and 30m
            MCO_CURATOR_LastBlast params ["_lbPos", "_lbT"];
            private _coalesced = ((CBA_missionTime - _lbT) < 1.5) && { (_lbPos distance2D _pos) < 30 };
            if (!_coalesced) then {
                MCO_CURATOR_LastBlast = [_pos, CBA_missionTime];
                private _bid = format ["blast_%1", round (CBA_missionTime * 10)];
                ["blast", createHashMapFromArray [
                    ["id", _bid],
                    ["cls", typeOf _unit],
                    ["k_side", _kSide],
                    ["k_player", _kPlayer],
                    ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
                ]] call mco_curator_fnc_enqueueEvent;
                [_bid, _pos] call MCO_CURATOR_QueueBlastLos;
            };
        };
    };
}];

// 2. ACE global events (unconscious, captives)
["ace_unconscious", {
    params ["_unit", "_state"];
    if (isNull _unit || {!isPlayer _unit}) exitWith {};
    private _pos = getPosASL _unit;
    ["ace_uncon", createHashMapFromArray [
        ["name", name _unit],
        ["state", _state],
        ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
    ]] call mco_curator_fnc_enqueueEvent;
}] call CBA_fnc_addEventHandler;

["ace_captives_setHandcuffed", {
    params ["_unit", "_state"];
    if (isNull _unit) exitWith {};
    private _pos = getPosASL _unit;
    ["ace_captive", createHashMapFromArray [
        ["gid", (group _unit) getVariable ["mco_curator_gid", -1]],
        ["state", _state],
        ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
    ]] call mco_curator_fnc_enqueueEvent;
}] call CBA_fnc_addEventHandler;

// 2b. Throttled player gunfire acoustic event (1 / 5s per player group -> enemy hearing + Hat B civ reactions)
["CAManBase", "FiredMan", {
    params ["_unit", "_weapon", "_muzzle", "", "", "", "", "_veh"];
    if (!isServer || {!isPlayer _unit}) exitWith {};
    if (_weapon in ["Throw", "Put"]) exitWith {};
    private _gk = str (group _unit);
    private _now = CBA_missionTime;
    if ((_now - (MCO_CURATOR_ShotThrottle getOrDefault [_gk, -99])) < 5) exitWith {};
    MCO_CURATOR_ShotThrottle set [_gk, _now];
    private _pos = getPosASL _unit;
    private _inVeh = _veh isNotEqualTo _unit;
    private _sup = (!_inVeh) && { ((_unit weaponAccessories _muzzle) param [0, ""]) != "" };
    private _heavy = _inVeh || { _weapon == secondaryWeapon _unit };
    ["shot", createHashMapFromArray [
        ["player", true],
        ["sup", _sup],
        ["heavy", _heavy],
        ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
    ]] call mco_curator_fnc_enqueueEvent;
}] call CBA_fnc_addClassEventHandler;

// 3. Human Zeus curator edit EHs (for ZEUS_YIELD & Shadow evaluation label source)
{
    private _cur = _x;
    _cur addEventHandler ["CuratorObjectPlaced", {
        params ["", "_entity"];
        private _p = getPosASL _entity;
        private _gid = (group _entity) getVariable ["mco_curator_gid", -1];
        ["zeus_edit", createHashMapFromArray [
            ["act", "object_placed"],
            ["cls", typeOf _entity],
            ["gid", _gid],
            ["pos", [round (_p select 0), round (_p select 1), round (_p select 2)]]
        ]] call mco_curator_fnc_enqueueEvent;
    }];
    _cur addEventHandler ["CuratorObjectEdited", {
        params ["", "_entity"];
        private _p = getPosASL _entity;
        private _gid = (group _entity) getVariable ["mco_curator_gid", -1];
        ["zeus_edit", createHashMapFromArray [
            ["act", "object_edited"],
            ["cls", typeOf _entity],
            ["gid", _gid],
            ["pos", [round (_p select 0), round (_p select 1), round (_p select 2)]]
        ]] call mco_curator_fnc_enqueueEvent;
    }];
    _cur addEventHandler ["CuratorWaypointPlaced", {
        params ["", "_grp", "_wpIdx"];
        private _wpPos = waypointPosition [_grp, _wpIdx];
        private _gid = [_grp, false] call mco_curator_fnc_assignGid;
        ["zeus_edit", createHashMapFromArray [
            ["act", "waypoint_placed"],
            ["gid", _gid],
            ["wp_type", waypointType [_grp, _wpIdx]],
            ["pos", [round (_wpPos select 0), round (_wpPos select 1), 0]]
        ]] call mco_curator_fnc_enqueueEvent;
    }];
} forEach allCurators;

// 4. ExtensionCallback wakeup
addMissionEventHandler ["ExtensionCallback", {
    params ["_name", "_func", "_data"];
    if (_name isNotEqualTo "mco_curator") exitWith {};
    if (_func isEqualTo "connected") then {
        [true] call MCO_CURATOR_QueueFullScan;
    };
}];

// 5. Queue initial static scan 8s after mission start (lets scripted ops finish spawning)
[{
    [false] call MCO_CURATOR_QueueFullScan;
}, [], 8] call CBA_fnc_waitAndExecute;

// 6. Single-Slot Frame Budgeter (runs 1 small <0.4ms chunk per 0.25s tick)
[{
    private _now = CBA_missionTime;

    // Detect MCO_OP_Begin / MCO_OP_Cleanup runId change
    private _curRunId = missionNamespace getVariable ["MCO_OP_RunId", -1];
    if (_curRunId != MCO_CURATOR_LastRunId) then {
        MCO_CURATOR_LastRunId = _curRunId;
        MCO_CURATOR_Meta = createHashMapFromArray [
            ["nextGid", 1],
            ["roster", createHashMap],
            ["ambientSpawns", 0],
            ["opStartTime", _now],
            ["runId", _curRunId]
        ];
        MCO_CURATOR_WorkQueue = [];
        [{ [false] call MCO_CURATOR_QueueFullScan; }, [], 6] call CBA_fnc_waitAndExecute;
    };

    // Slot priority 1: Poll 1 incoming sidecar command
    if !(missionNamespace getVariable ["MCO_CURATOR_MOCK_CAPTURE", false]) then {
        private _poll = "mco_curator" callExtension ["poll", []];
        if ((_poll select 1) == 0 && { (_poll select 0) != "" }) exitWith {
            [_poll select 0] call mco_curator_fnc_handleCommand;
        };
    };

    // Slot priority 2: Execute 1 queued scan / LOS chunk
    if (count MCO_CURATOR_WorkQueue > 0) exitWith {
        private _job = MCO_CURATOR_WorkQueue deleteAt 0;
        _job params ["_jType", "_jArg"];
        if (_jType == "scan") then {
            _jArg call mco_curator_fnc_scanChunk;
        };
    };

    // Slot priority 3: Flush event ring-buffer (at most every 2s)
    if (count MCO_CURATOR_Events > 0 && { _now >= MCO_CURATOR_NextEventFlush }) exitWith {
        MCO_CURATOR_NextEventFlush = _now + 2;
        private _evCopy = +MCO_CURATOR_Events;
        MCO_CURATOR_Events = [];
        [createHashMapFromArray [
            ["k", "events"],
            ["t", _now],
            ["ev", _evCopy]
        ]] call mco_curator_fnc_sendPacket;
    };

    // Slot priority 4: Continue active Slice B 5-group sweep
    if (count MCO_CURATOR_ActiveSliceB > 0) exitWith {
        private _chunk = MCO_CURATOR_ActiveSliceB select [0, 5];
        MCO_CURATOR_ActiveSliceB deleteRange [0, (count _chunk) min 5];
        private _isFinal = (count MCO_CURATOR_ActiveSliceB == 0);
        [_chunk, MCO_CURATOR_ActiveSweepId, _isFinal] call mco_curator_fnc_sliceB;
    };

    // Slot priority 5: Schedule Slice A (every 18s)
    if (_now >= MCO_CURATOR_NextSliceA) exitWith {
        MCO_CURATOR_NextSliceA = _now + 18;
        call mco_curator_fnc_sliceA;
    };

    // Slot priority 6: Start Slice B sweep (every 30s)
    if (_now >= MCO_CURATOR_NextSliceB) exitWith {
        MCO_CURATOR_NextSliceB = _now + 30;
        MCO_CURATOR_SweepId = MCO_CURATOR_SweepId + 1;
        MCO_CURATOR_ActiveSweepId = MCO_CURATOR_SweepId;
        MCO_CURATOR_ActiveSliceB = allGroups select {
            (side _x in [east, independent, civilian])
            && { (count units _x > 0) || { (_x getVariable ["mco_curator_gid", -1]) >= 0 } }
        };
    };

    // Slot priority 7: Schedule Slice C (every 50s)
    if (_now >= MCO_CURATOR_NextSliceC) exitWith {
        MCO_CURATOR_NextSliceC = _now + 50;
        call mco_curator_fnc_sliceC;
    };
}, 0.25, []] call CBA_fnc_addPerFrameHandler;

diag_log "[MCO CURATOR] Initialized server telemetry & single-slot frame budgeter.";
