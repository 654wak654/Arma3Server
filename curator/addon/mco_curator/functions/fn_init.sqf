if (!isServer) exitWith {};
if (!isNil "MCO_CURATOR_INIT_DONE") exitWith {};
MCO_CURATOR_INIT_DONE = true;

MCO_CURATOR_NextGid = 1;
MCO_CURATOR_SessionSalt = format ["%1_%2", floor (random 999999), round (diag_tickTime * 100)];
MCO_CURATOR_MakeEpoch = {
    params ["_runId"];
    format ["%1:%2:%3", missionName, MCO_CURATOR_SessionSalt, _runId]
};
MCO_CURATOR_OpEpoch = [missionNamespace getVariable ["MCO_OP_RunId", -1]] call MCO_CURATOR_MakeEpoch;

MCO_CURATOR_Meta = createHashMapFromArray [
    ["epoch", MCO_CURATOR_OpEpoch],
    ["roster", createHashMap],
    ["ambientSpawns", 0],
    ["opStartTime", CBA_missionTime],
    ["runId", missionNamespace getVariable ["MCO_OP_RunId", -1]]
];
MCO_CURATOR_Events = [];
MCO_CURATOR_WorkQueue = [];
MCO_CURATOR_ShotThrottle = createHashMap;
MCO_CURATOR_SupCache = createHashMap;
MCO_CURATOR_OrdThrottle = createHashMap;
MCO_CURATOR_ZeusThrottle = createHashMap;
MCO_CURATOR_DirtyMarkers = createHashMap;
MCO_CURATOR_TaskStates = createHashMap;
MCO_CURATOR_LastBlast = [[0, 0, 0], -99];
MCO_CURATOR_BlastSeq = 0;
MCO_CURATOR_LastRunId = missionNamespace getVariable ["MCO_OP_RunId", -1];
MCO_CURATOR_SweepId = 0;
MCO_CURATOR_NextSliceA = CBA_missionTime + 6;
MCO_CURATOR_NextSliceB = CBA_missionTime + 12;
MCO_CURATOR_NextSliceC = CBA_missionTime + 20;
MCO_CURATOR_NextEventFlush = CBA_missionTime + 2;
MCO_CURATOR_NextTaskCheck = CBA_missionTime + 4;
MCO_CURATOR_ActiveSliceB = [];
MCO_CURATOR_ActiveSweepId = 0;
MCO_CURATOR_ScanPending = true;
MCO_CURATOR_ScanTok = 0;

// Shared server-side helpers (single source of truth across scan, slice, assignGid, and actions)
MCO_CURATOR_EnemySides = {
    [east, independent] select { (_x getFriend west) < 0.6 }
};

MCO_CURATOR_HasLrPack = {
    params ["_u"];
    (_u getVariable ["lambs_danger_dangerRadio", false])
    || { "b_radiobag_01_" in (toLowerANSI (backpack _u)) }
    || { getNumber (configFile >> "CfgVehicles" >> backpack _u >> "tf_hasLRradio") == 1 }
};

MCO_CURATOR_HasSrRadio = {
    params ["_u"];
    (((assignedItems _u) + (items _u)) findIf { _x isKindOf ["ItemRadio", configFile >> "CfgWeapons"] }) >= 0
};

MCO_CURATOR_GiveSrRadio = {
    params ["_u", ["_grp", grpNull]];
    if (isNull _u || { !alive _u }) exitWith { false };
    if (isNull _grp) then { _grp = group _u; };
    private _facL = toLowerANSI (faction _u);
    if ("ind_l_f" in _facL || { "looter" in _facL }) exitWith { false };
    private _radioCls = if (side _grp == east) then { "TFAR_fadak" } else { "TFAR_anprc148jem" };
    if !(isClass (configFile >> "CfgWeapons" >> _radioCls)) then { _radioCls = "ItemRadio"; };
    _u linkItem _radioCls;
    true
};

MCO_CURATOR_SendAudit = {
    params ["_aid", "_snapId", "_kind", "_ok", "_reason"];
    [createHashMapFromArray [
        ["k", "action_audit"],
        ["t", CBA_missionTime],
        ["action_id", _aid],
        ["snapshot_id", _snapId],
        ["kind", _kind],
        ["ok", _ok],
        ["reason", _reason]
    ]] call mco_curator_fnc_sendPacket;
};

MCO_CURATOR_EmitShot = {
    params ["_unit", "_weapon", "_muzzle", "_ammo", "_veh", "_isPlayerShot"];
    if (_weapon in ["Throw", "Put"]) exitWith {};
    private _g = group _unit;
    private _gid = if (_isPlayerShot) then { -1 } else { _g getVariable ["mco_curator_gid", -1] };

    private _inVeh = !isNull _veh;
    private _m0 = if (!_inVeh && { _muzzle == _weapon }) then { (_unit weaponAccessories _weapon) param [0, ""] } else { "" };
    private _sup = false;
    if (_m0 != "") then {
        if (_m0 in MCO_CURATOR_SupCache) then {
            _sup = MCO_CURATOR_SupCache get _m0;
        } else {
            private _ii = configFile >> "CfgWeapons" >> _m0 >> "ItemInfo";
            _sup = (getNumber (_ii >> "soundTypeIndex") == 1) || { isNumber (_ii >> "AmmoCoef" >> "audibleFire") && { getNumber (_ii >> "AmmoCoef" >> "audibleFire") < 0.7 } };
            MCO_CURATOR_SupCache set [_m0, _sup];
        };
    };
    private _heavy = _inVeh || { _weapon == secondaryWeapon _unit } || { _ammo isKindOf "RocketCore" } || { _ammo isKindOf "MissileCore" } || { _ammo isKindOf "ShellCore" };
    private _pos = getPosASL _unit;

    private _loud = if (_heavy) then { "h" } else { if (_sup) then { "s" } else { "l" } };
    private _key = if (_isPlayerShot) then {
        format ["%1_%2_%3_%4", _g, floor ((_pos select 0) / 300), floor ((_pos select 1) / 300), _loud]
    } else {
        format ["g_%1", _gid]
    };
    private _now = CBA_missionTime;
    if ((_now - (MCO_CURATOR_ShotThrottle getOrDefault [_key, -99])) < 5) exitWith {};
    MCO_CURATOR_ShotThrottle set [_key, _now];

    private _data = createHashMapFromArray [
        ["player", _isPlayerShot],
        ["sup", _sup],
        ["heavy", _heavy],
        ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
    ];
    if (!_isPlayerShot) then {
        _data set ["gid", _gid];
        _data set ["side", str (side _g)];
    };
    ["shot", _data] call mco_curator_fnc_enqueueEvent;
};

MCO_CURATOR_SerializeMarker = {
    params ["_m", ["_ch", -1], ["_by", ""], ["_perm", false]];
    if (_m == "") exitWith { nil };
    private _sh = markerShape _m;
    if (_sh == "" || { _sh == "POLYLINE" }) exitWith { nil };
    private _tp = markerType _m;
    private _txt = markerText _m;
    private _al = markerAlpha _m;
    if (_al <= 0.01 || { _sh == "ICON" && { _tp == "Empty" || { _tp == "" } } && { _txt == "" } }) exitWith { nil };

    private _mp = getMarkerPos _m;
    private _ms = getMarkerSize _m;
    private _cn = markerColor _m;
    private _rawCol = getArray (configFile >> "CfgMarkerColors" >> _cn >> "color");
    if (_rawCol isEqualTo [] && { _sh == "ICON" } && { _tp != "" }) then {
        _rawCol = getArray (configFile >> "CfgMarkers" >> _tp >> "color");
    };
    private _col = [];
    {
        private _v = if (_x isEqualType "") then { call compile _x } else { _x };
        if (_v isEqualType 0) then { _col pushBack ((round (_v * 100)) / 100); };
    } forEach _rawCol;
    if (count _col < 3) then { _col = [0.9, 0.9, 0.9, 1]; };
    if (count _col == 3) then { _col pushBack 1; };

    createHashMapFromArray [
        ["id", _m],
        ["sh", _sh],
        ["tp", _tp],
        ["br", markerBrush _m],
        ["cn", _cn],
        ["col", _col],
        ["txt", _txt],
        ["pos", [round (_mp select 0), round (_mp select 1)]],
        ["sz", [round ((_ms select 0) * 10) / 10, round ((_ms select 1) * 10) / 10]],
        ["dir", round (markerDir _m)],
        ["al", round (_al * 100) / 100],
        ["ch", _ch],
        ["by", _by],
        ["perm", _perm]
    ]
};

MCO_CURATOR_EmitOrdnance = {
    params ["_unit", "_ammo", "_proj"];
    if (_ammo == "") exitWith {};
    private _isSmoke = _ammo isKindOf "SmokeShell";
    private _isFlare = (_ammo isKindOf "FlareCore") || { _ammo isKindOf "Chemlight_base" };
    private _isRocket = (_ammo isKindOf "RocketCore") || { _ammo isKindOf "MissileCore" };
    private _isMortar = (_ammo isKindOf "ShellBase") || { _ammo isKindOf "SubmunitionBase" };
    private _isGren = (!_isSmoke && { !_isFlare }) && { (_ammo isKindOf "Grenade") || { _ammo isKindOf "GrenadeCore" } };
    if !(_isSmoke || { _isFlare } || { _isRocket } || { _isMortar } || { _isGren }) exitWith {};

    private _kind = if (_isSmoke) then { "smoke" } else {
        if (_isFlare) then { "flare" } else {
            if (_isRocket) then { "rocket" } else {
                if (_isMortar) then { "mortar" } else { "grenade" }
            }
        }
    };
    private _al = toLowerANSI _ammo;
    private _col = "white";
    if ("red" in _al) then { _col = "red"; } else {
        if ("green" in _al) then { _col = "green"; } else {
            if ("blue" in _al) then { _col = "blue"; } else {
                if ("yellow" in _al) then { _col = "yellow"; } else {
                    if ("purple" in _al) then { _col = "purple"; } else {
                        if ("orange" in _al) then { _col = "orange"; };
                    };
                };
            };
        };
    };

    private _p0 = getPosASL _unit;
    private _dir = round (getDir _unit);
    private _g = group _unit;
    if !(isPlayer _unit) then {
        private _okKey = format ["%1_%2", _g, _kind];
        private _oNow = CBA_missionTime;
        if ((_oNow - (MCO_CURATOR_OrdThrottle getOrDefault [_okKey, -99])) < 2) exitWith { _kind = ""; };
        MCO_CURATOR_OrdThrottle set [_okKey, _oNow];
    };
    if (_kind == "") exitWith {};
    private _by = if (isPlayer _unit) then { name _unit } else { format ["G%1", _g getVariable ["mco_curator_gid", -1]] };
    private _meta = createHashMapFromArray [
        ["k", _kind],
        ["col", _col],
        ["cls", _ammo],
        ["side", str (side _g)],
        ["player", isPlayer _unit],
        ["by", _by],
        ["dir", _dir],
        ["pos", [round (_p0 select 0), round (_p0 select 1), round (_p0 select 2)]]
    ];
    if (isPlayer _unit) then {
        _meta set ["uid", getPlayerUID _unit];
    } else {
        private _ogid = _g getVariable ["mco_curator_gid", -1];
        if (_ogid >= 0) then { _meta set ["gid", _ogid]; };
    };

    if ((_isSmoke || { _isFlare } || { _isGren }) && { !isNull _proj }) then {
        [{
            params ["_pr", "_m"];
            if (!isNull _pr) then {
                private _lp = getPosASL _pr;
                _m set ["pos", [round (_lp select 0), round (_lp select 1), round (_lp select 2)]];
            };
            ["ordnance", _m] call mco_curator_fnc_enqueueEvent;
        }, [_proj, _meta], 2.2] call CBA_fnc_waitAndExecute;
    } else {
        ["ordnance", _meta] call mco_curator_fnc_enqueueEvent;
    };
};

// Helper: Queue chunked explosion observer LOS sweep (3.5 km ground, 6 km air); returns chunk count
MCO_CURATOR_QueueBlastLos = {
    params ["_blastId", "_blastPosASL"];
    private _enemySides = call MCO_CURATOR_EnemySides;
    private _pairs = [];
    {
        private _sd = side _x;
        if !(_sd in _enemySides) then { continue };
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

    private _chunks = 0;
    if !(_pairs isEqualTo []) then {
        private _q = MCO_CURATOR_WorkQueue;
        for "_i" from 0 to ((count _pairs) - 1) step 30 do {
            _q pushBack ["scan", ["los", [_blastId, "blast", _pairs select [_i, 30]]]];
            _chunks = _chunks + 1;
        };
    };
    _chunks
};

// Helper: Queue chunked mission delta scan (used on op start, runId change, or resync)
MCO_CURATOR_QueueFullScan = {
    params [["_isResync", false]];
    MCO_CURATOR_ScanPending = false;
    if (!_isResync) then {
        // Clear buffered pre-scan startup marker/event chatter; scan_meta captures authoritative baseline
        MCO_CURATOR_Events = [];
        MCO_CURATOR_DirtyMarkers = createHashMap;
        MCO_CURATOR_TaskStates = createHashMap;
        MCO_CURATOR_NextSliceA = CBA_missionTime + 8;
        MCO_CURATOR_NextSliceB = CBA_missionTime + 15;
        MCO_CURATOR_NextSliceC = CBA_missionTime + 25;
        MCO_CURATOR_NextTaskCheck = CBA_missionTime + 4;
    };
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
    private _enemySides = call MCO_CURATOR_EnemySides;
    private _ePts = [];
    {
        if (side _x in _enemySides) then {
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
                _losPairs pushBack [format ["%1_%2", _g1 min _g2, _g1 max _g2], _p1, _p2];
            };
        };
    };
    for "_i" from 0 to ((count _losPairs) - 1) step 30 do {
        _q pushBack ["scan", ["los", ["static_sr", "static_sr", _losPairs select [_i, 30]]]];
    };

    _q pushBack ["scan", ["done", _isResync]];
};

// Helper: Wait for scripted mission spawning to stabilize before queuing baseline scan
MCO_CURATOR_ScheduleStableScan = {
    params [["_minDelay", 4], ["_maxWait", 25]];
    MCO_CURATOR_ScanPending = true;
    MCO_CURATOR_ScanTok = MCO_CURATOR_ScanTok + 1;
    private _tok = MCO_CURATOR_ScanTok;
    private _deadline = CBA_missionTime + _maxWait;
    private _poll = {
        params ["_tok", "_deadline", "_prevSig", "_stableTicks", "_self"];
        if (_tok != MCO_CURATOR_ScanTok) exitWith {};
        private _sig = [
            count allUnits,
            count allGroups,
            count (missionNamespace getVariable ["MCO_OP_Tasks", []]),
            count allMapMarkers
        ];
        private _nextStable = if (_sig isEqualTo _prevSig) then { _stableTicks + 1 } else { 0 };
        if (_nextStable >= 2 || { CBA_missionTime >= _deadline }) exitWith {
            [false] call MCO_CURATOR_QueueFullScan;
        };
        [_self, [_tok, _deadline, _sig, _nextStable, _self], 2] call CBA_fnc_waitAndExecute;
    };
    [_poll, [_tok, _deadline, [], 0, _poll], _minDelay] call CBA_fnc_waitAndExecute;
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
        private _killerUnit = if (!isNull _aceInst) then { _aceInst } else { _realKiller };
        if (!isNull _aceInst) then {
            _kPlayer = isPlayer _aceInst;
            _kSide = str (side group _aceInst);
        };
        private _kName = if (!isNull _killerUnit) then { name _killerUnit } else { "" };
        private _kUid = if (!isNull _killerUnit && { isPlayer _killerUnit }) then { getPlayerUID _killerUnit } else { "" };
        private _kPos = if (!isNull _killerUnit) then { private _kp = getPosASL _killerUnit; [round (_kp select 0), round (_kp select 1), round (_kp select 2)] } else { [] };
        private _kWep = "";
        if (!isNull _killerUnit) then {
            private _kv = vehicle _killerUnit;
            _kWep = if (_kv isNotEqualTo _killerUnit) then { format ["%1 (%2)", typeOf _kv, currentWeapon _kv] } else { currentWeapon _killerUnit };
        };
        private _isPlayer = isPlayer _unit;
        private _evData = createHashMapFromArray [
            ["gid", _gid],
            ["side", _uSide],
            ["player", _isPlayer],
            ["name", name _unit],
            ["k_side", _kSide],
            ["k_player", _kPlayer],
            ["k_name", _kName],
            ["k_uid", _kUid],
            ["k_pos", _kPos],
            ["wep", _kWep],
            ["uc", _unit getVariable ["ACE_isUnconscious", false]],
            ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
        ];
        if (_isPlayer) then { _evData set ["uid", getPlayerUID _unit]; };
        if (!isNull _killerUnit && { !_kPlayer }) then {
            private _kGid = (group _killerUnit) getVariable ["mco_curator_gid", -1];
            if (_kGid >= 0) then { _evData set ["k_gid", _kGid]; };
        };
        [if (_isCiv) then { "civ_killed" } else { "unit_killed" }, _evData] call mco_curator_fnc_enqueueEvent;
    } else {
        if (_unit isKindOf "Animal") exitWith {};
        private _isRealStruct =
            (_unit isKindOf "House_F")
            && { !(_unit isKindOf "Wall_F") }
            && { !(_unit isKindOf "Lamps_base_F") }
            && { !(_unit isKindOf "PowerLines_base_F") }
            && { !(_unit isKindOf "PowerLines_Small_base_F") }
            && { private _ul = toLowerANSI (typeOf _unit); !("fence" in _ul) && { !("pole" in _ul) } };
        if ((_unit isKindOf "AllVehicles") || { _isRealStruct } || { _unit in (missionNamespace getVariable ["MCO_OP_Objects", []]) }) then {
            // Coalesce blasts within 1.5s and 30m
            MCO_CURATOR_LastBlast params ["_lbPos", "_lbT"];
            private _coalesced = ((CBA_missionTime - _lbT) < 1.5) && { (_lbPos distance2D _pos) < 30 };
            if (!_coalesced) then {
                MCO_CURATOR_LastBlast = [_pos, CBA_missionTime];
                MCO_CURATOR_BlastSeq = MCO_CURATOR_BlastSeq + 1;
                private _bid = format ["blast_%1_%2", round (CBA_missionTime * 10), MCO_CURATOR_BlastSeq];
                private _lc = [_bid, _pos] call MCO_CURATOR_QueueBlastLos;
                private _bData = createHashMapFromArray [
                    ["id", _bid],
                    ["cls", typeOf _unit],
                    ["k_side", _kSide],
                    ["k_player", _kPlayer],
                    ["lc", _lc],
                    ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
                ];
                if (_unit isKindOf "AllVehicles") then {
                    private _vid = netId _unit;
                    if (_vid != "") then { _bData set ["vid", _vid]; };
                    private _bgid = -1;
                    private _crew = crew _unit;
                    if !(_crew isEqualTo []) then {
                        _bgid = (group (_crew select 0)) getVariable ["mco_curator_gid", -1];
                    };
                    if (_bgid < 0) then {
                        _bgid = (group _unit) getVariable ["mco_curator_gid", -1];
                    };
                    if (_bgid >= 0) then { _bData set ["gid", _bgid]; };
                };
                ["blast", _bData] call mco_curator_fnc_enqueueEvent;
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
        ["uid", getPlayerUID _unit],
        ["name", name _unit],
        ["state", _state],
        ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
    ]] call mco_curator_fnc_enqueueEvent;
}] call CBA_fnc_addEventHandler;

["ace_captiveStatusChanged", {
    params ["_unit", "_state", ["_type", ""]];
    if (isNull _unit || { _type != "SetHandcuffed" }) exitWith {};
    private _pos = getPosASL _unit;
    ["ace_captive", createHashMapFromArray [
        ["gid", (group _unit) getVariable ["mco_curator_gid", -1]],
        ["state", _state],
        ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
    ]] call mco_curator_fnc_enqueueEvent;
}] call CBA_fnc_addEventHandler;

// 2b. Throttled player gunfire + low-volume special ordnance FX (smokes, flares, grenades, rockets, mortars)
["CAManBase", "FiredMan", {
    params ["_unit", "_weapon", "_muzzle", "", "_ammo", "", "_proj", "_veh"];
    if (!isServer || { isNull _unit }) exitWith {};
    if (isPlayer _unit) then {
        [_unit, _weapon, _muzzle, _ammo, _veh, true] call MCO_CURATOR_EmitShot;
    };
    [_unit, _ammo, _proj] call MCO_CURATOR_EmitOrdnance;
}] call CBA_fnc_addClassEventHandler;

// 2b2. Immediate player respawn & vehicle mount/dismount keyframes (eliminates 8s slice_a lag)
addMissionEventHandler ["EntityRespawned", {
    params ["_newEntity", "_oldEntity"];
    if (isNull _newEntity || { !isPlayer _newEntity }) exitWith {};
    private _rp = getPosASL _newEntity;
    ["player_respawn", createHashMapFromArray [
        ["uid", getPlayerUID _newEntity],
        ["name", name _newEntity],
        ["dir", round (getDir _newEntity)],
        ["pos", [round (_rp select 0), round (_rp select 1), round (_rp select 2)]]
    ]] call mco_curator_fnc_enqueueEvent;
}];

["CAManBase", "GetInMan", {
    params ["_unit", "", "_veh"];
    if (!isServer || { isNull _unit } || { !isPlayer _unit } || { isNull _veh }) exitWith {};
    private _vp = getPosASL _veh;
    ["player_veh", createHashMapFromArray [
        ["uid", getPlayerUID _unit],
        ["name", name _unit],
        ["in", true],
        ["vh", typeOf _veh],
        ["vid", netId _veh],
        ["a", alive _unit],
        ["u", _unit getVariable ["ACE_isUnconscious", false]],
        ["dir", round (getDir _veh)],
        ["pos", [round (_vp select 0), round (_vp select 1), round (_vp select 2)]]
    ]] call mco_curator_fnc_enqueueEvent;
}] call CBA_fnc_addClassEventHandler;

["CAManBase", "GetOutMan", {
    params ["_unit", "", "_veh"];
    if (!isServer || { isNull _unit } || { !isPlayer _unit }) exitWith {};
    private _up = getPosASL _unit;
    ["player_veh", createHashMapFromArray [
        ["uid", getPlayerUID _unit],
        ["name", name _unit],
        ["in", false],
        ["vh", ""],
        ["vid", ""],
        ["a", alive _unit],
        ["u", _unit getVariable ["ACE_isUnconscious", false]],
        ["dir", round (getDir _unit)],
        ["pos", [round (_up select 0), round (_up select 1), round (_up select 2)]]
    ]] call mco_curator_fnc_enqueueEvent;
}] call CBA_fnc_addClassEventHandler;

// 2c. Live timed map markers (player-placed & dynamic mission markers with RGBA, direction, author)
addMissionEventHandler ["MarkerCreated", {
    params ["_marker", "_channelNumber", "_owner", "_local"];
    private _by = if (!isNull _owner) then { name _owner } else { "" };
    private _sm = [_marker, _channelNumber, _by, false] call MCO_CURATOR_SerializeMarker;
    if (!isNil "_sm") then {
        ["marker_set", _sm] call mco_curator_fnc_enqueueEvent;
    };
}];

addMissionEventHandler ["MarkerUpdated", {
    params ["_marker", "_local"];
    MCO_CURATOR_DirtyMarkers set [_marker, true];
}];

addMissionEventHandler ["MarkerDeleted", {
    params ["_marker", "_local"];
    MCO_CURATOR_DirtyMarkers deleteAt _marker;
    ["marker_del", createHashMapFromArray [["id", _marker]]] call mco_curator_fnc_enqueueEvent;
}];

// 3. Human Zeus curator edit EHs (client-side JIP watcher -> CBA serverEvent -> ZEUS_YIELD & labels)
["mco_curator_zeus_ev", {
    params ["_sender", "_cur", "_act", "_target", ["_extra", []]];
    if (!isServer || {isNull _cur} || {!(_cur in allCurators)}) exitWith {};
    private _assigned = getAssignedCuratorUnit _cur;
    if (!isNull _assigned && {!isNull _sender} && {_assigned isNotEqualTo _sender}) exitWith {};

    private _now = CBA_missionTime;
    private _thId = if (_target isEqualType objNull && {!isNull _target}) then {
        if (_target isKindOf "CAManBase") then { str (group _target) } else { netId _target }
    } else {
        str _target
    };
    private _thKey = format ["%1_%2", _act, _thId];
    if ((_now - (MCO_CURATOR_ZeusThrottle getOrDefault [_thKey, -99])) < 0.75) exitWith {};
    MCO_CURATOR_ZeusThrottle set [_thKey, _now];

    private _gid = -1;
    private _cls = "";
    private _wpType = "";
    private _pos = [0, 0, 0];

    if (_act in ["waypoint_placed", "waypoint_edited"]) then {
        if (_target isEqualType grpNull && {!isNull _target}) then {
            _target setVariable ["mco_curator_orderSeq", (_target getVariable ["mco_curator_orderSeq", 0]) + 1];
            if (side _target in [east, independent, civilian]) then {
                _gid = [_target, false] call mco_curator_fnc_assignGid;
            };
            private _wpIdx = _extra param [0, -1];
            if (_wpIdx >= 0) then {
                _wpType = waypointType [_target, _wpIdx];
                private _wpP = waypointPosition [_target, _wpIdx];
                _pos = [round (_wpP param [0, 0]), round (_wpP param [1, 0]), 0];
            };
        };
    } else {
        if (_target isEqualType objNull && {!isNull _target}) then {
            _cls = typeOf _target;
            private _p = getPosASL _target;
            _pos = [round (_p select 0), round (_p select 1), round (_p select 2)];
            private _g = group _target;
            if (!isNull _g && {side _g in [east, independent, civilian]}) then {
                if (_act == "object_edited") then {
                    _g setVariable ["mco_curator_orderSeq", (_g getVariable ["mco_curator_orderSeq", 0]) + 1];
                };
                _gid = _g getVariable ["mco_curator_gid", -1];
                if (_gid < 0 && {_act in ["object_placed", "object_edited"]} && {({ alive _x } count units _g) > 0}) then {
                    if (_act == "object_placed") then {
                        _g setVariable ["mco_curator_origin", "zeus"];
                    };
                    _gid = [_g, false] call mco_curator_fnc_assignGid;
                };
            };
        } else {
            if (_extra isEqualType [] && {count _extra >= 2}) then {
                _cls = _extra param [0, ""];
                private _p = _extra param [1, [0, 0, 0]];
                _pos = [round (_p param [0, 0]), round (_p param [1, 0]), round (_p param [2, 0])];
                if (count _extra >= 3 && { (_extra select 2) isEqualType 0 }) then {
                    _gid = _extra select 2;
                };
            };
        };
    };

    private _evData = createHashMapFromArray [
        ["act", _act],
        ["cls", _cls],
        ["gid", _gid],
        ["pos", _pos]
    ];
    if (_wpType != "") then { _evData set ["wp_type", _wpType]; };
    if (!isNull _sender) then { _evData set ["by", name _sender]; };
    ["zeus_edit", _evData] call mco_curator_fnc_enqueueEvent;
}] call CBA_fnc_addEventHandler;

// Push lightweight JIP client hook catching module, #adminLogged, script/ZEN/ACE assignCurator & respawn
[{
    if (!hasInterface) exitWith {};
    if (!isNil "MCO_CURATOR_CLIENT_ZEUS_HOOKED") exitWith {};
    MCO_CURATOR_CLIENT_ZEUS_HOOKED = true;

    private _bindCur = {
        params ["_cur"];
        if (isNull _cur || {_cur getVariable ["mco_curator_eh_bound", false]}) exitWith {};
        _cur setVariable ["mco_curator_eh_bound", true];
        _cur addEventHandler ["CuratorObjectPlaced", {
            params ["_c", "_ent"];
            if (isNull _ent) exitWith {};
            ["mco_curator_zeus_ev", [missionNamespace getVariable ["ace_player", player], _c, "object_placed", _ent, []]] call CBA_fnc_serverEvent;
        }];
        _cur addEventHandler ["CuratorObjectEdited", {
            params ["_c", "_ent"];
            if (isNull _ent) exitWith {};
            ["mco_curator_zeus_ev", [missionNamespace getVariable ["ace_player", player], _c, "object_edited", _ent, []]] call CBA_fnc_serverEvent;
        }];
        _cur addEventHandler ["CuratorObjectDeleted", {
            params ["_c", "_ent"];
            if (isNull _ent) exitWith {};
            private _dgid = (group _ent) getVariable ["mco_curator_gid", -1];
            ["mco_curator_zeus_ev", [missionNamespace getVariable ["ace_player", player], _c, "object_deleted", objNull, [typeOf _ent, getPosASL _ent, _dgid]]] call CBA_fnc_serverEvent;
        }];
        _cur addEventHandler ["CuratorWaypointPlaced", {
            params ["_c", "_grp", "_wpIdx"];
            if (isNull _grp) exitWith {};
            ["mco_curator_zeus_ev", [missionNamespace getVariable ["ace_player", player], _c, "waypoint_placed", _grp, [_wpIdx]]] call CBA_fnc_serverEvent;
        }];
        _cur addEventHandler ["CuratorWaypointEdited", {
            params ["_c", "_grp", "_wpIdx"];
            if (isNull _grp) exitWith {};
            ["mco_curator_zeus_ev", [missionNamespace getVariable ["ace_player", player], _c, "waypoint_edited", _grp, [_wpIdx]]] call CBA_fnc_serverEvent;
        }];
    };

    [{
        params ["_bindFn"];
        private _p = missionNamespace getVariable ["ace_player", player];
        if (isNull _p) exitWith {};
        private _c0 = getAssignedCuratorLogic _p;
        if (!isNull _c0) then { [_c0] call _bindFn; };
        {
            if (!isNull _x && { (getAssignedCuratorUnit _x) isEqualTo _p }) then {
                [_x] call _bindFn;
            };
        } forEach allCurators;
    }, 2, _bindCur] call CBA_fnc_addPerFrameHandler;
}] remoteExec ["call", 0, "MCO_CURATOR_ZeusHook"];

// 4. ExtensionCallback wakeup (sidecar requests explicit resync on cold boot; avoid transient-blip rescans)
addMissionEventHandler ["ExtensionCallback", {
    params ["_name", "_func", "_data"];
    if (_name isNotEqualTo "mco_curator") exitWith {};
    if (_func isEqualTo "connected") then {
        diag_log "[MCO CURATOR] Extension connected to sidecar.";
    };
}];

// 5. Queue initial static scan once mission startup spawning stabilizes
[6, 20] call MCO_CURATOR_ScheduleStableScan;

// 6. Single-Slot Frame Budgeter (runs 1 small <0.4ms chunk per 0.25s tick)
[{
    private _now = CBA_missionTime;

    // Detect MCO_OP_Begin / MCO_OP_Cleanup runId change (keep MCO_CURATOR_NextGid strictly monotonic!)
    private _curRunId = missionNamespace getVariable ["MCO_OP_RunId", -1];
    if (_curRunId != MCO_CURATOR_LastRunId) then {
        MCO_CURATOR_LastRunId = _curRunId;
        MCO_CURATOR_OpEpoch = [_curRunId] call MCO_CURATOR_MakeEpoch;
        MCO_CURATOR_Meta = createHashMapFromArray [
            ["epoch", MCO_CURATOR_OpEpoch],
            ["roster", createHashMap],
            ["ambientSpawns", 0],
            ["opStartTime", _now],
            ["runId", _curRunId]
        ];
        MCO_CURATOR_WorkQueue = [];
        MCO_CURATOR_ActiveSliceB = [];
        MCO_CURATOR_Events = [];
        MCO_CURATOR_ShotThrottle = createHashMap;
        MCO_CURATOR_OrdThrottle = createHashMap;
        MCO_CURATOR_DirtyMarkers = createHashMap;
        MCO_CURATOR_TaskStates = createHashMap;
        MCO_CURATOR_ZeusThrottle = createHashMap;
        MCO_CURATOR_BlastSeq = 0;
        MCO_CURATOR_MortarPauseUntil = -1;
        [4, 25] call MCO_CURATOR_ScheduleStableScan;
    };

    // Slot priority 1: Poll 1 incoming sidecar command (strictly 1 job per PFH tick)
    private _handledCmd = false;
    if !(missionNamespace getVariable ["MCO_CURATOR_MOCK_CAPTURE", false]) then {
        private _poll = "mco_curator" callExtension ["poll", []];
        if ((_poll select 1) == 0 && { (_poll select 0) != "" }) then {
            [_poll select 0] call mco_curator_fnc_handleCommand;
            _handledCmd = true;
        } else {
            if ((_poll select 1) == 3) then {
                diag_log format ["[MCO CURATOR] WARNING: truncated command dropped: %1", _poll select 0];
            };
        };
    };
    if (_handledCmd) exitWith {};

    // Slot priority 2: Execute 1 queued scan / LOS chunk
    if (count MCO_CURATOR_WorkQueue > 0) exitWith {
        private _job = MCO_CURATOR_WorkQueue deleteAt 0;
        _job params ["_jType", "_jArg"];
        if (_jType == "scan") then {
            _jArg call mco_curator_fnc_scanChunk;
        };
    };

    // Hold regular telemetry slices/events while waiting for new op's baseline scan
    if (MCO_CURATOR_ScanPending) exitWith {};

    // Lightweight 2s task state diff check (eliminates 50s slice_c task-transition lag)
    if (_now >= MCO_CURATOR_NextTaskCheck) then {
        MCO_CURATOR_NextTaskCheck = _now + 2;
        private _tIds = missionNamespace getVariable ["MCO_OP_Tasks", []];
        if (_tIds isEqualTo []) then {
            private _pl = call BIS_fnc_listPlayers;
            if !(_pl isEqualTo []) then { _tIds = (_pl select 0) call BIS_fnc_tasksUnit; };
        };
        {
            private _st = _x call BIS_fnc_taskState;
            if (_st != "" && { (MCO_CURATOR_TaskStates getOrDefault [_x, ""]) != _st }) then {
                MCO_CURATOR_TaskStates set [_x, _st];
                private _desc = _x call BIS_fnc_taskDescription;
                private _dest = _x call BIS_fnc_taskDestination;
                private _tDescRaw = _desc param [0, ""];
                private _tTitleRaw = _desc param [1, ""];
                private _tDesc = if (_tDescRaw isEqualType []) then { _tDescRaw param [0, ""] } else { _tDescRaw };
                private _tTitle = if (_tTitleRaw isEqualType []) then { _tTitleRaw param [0, ""] } else { _tTitleRaw };
                private _dp = if (_dest isEqualType [] && { count _dest >= 2 }) then { [round (_dest select 0), round (_dest select 1)] } else { [] };
                ["task_state", createHashMapFromArray [
                    ["id", _x],
                    ["state", _st],
                    ["title", _tTitle],
                    ["desc", _tDesc],
                    ["pos", _dp]
                ]] call mco_curator_fnc_enqueueEvent;
            };
        } forEach _tIds;
    };

    // Slot priority 3: Flush event ring-buffer & coalesced dirty markers (at most every 2s)
    if ((count MCO_CURATOR_Events > 0 || { count MCO_CURATOR_DirtyMarkers > 0 }) && { _now >= MCO_CURATOR_NextEventFlush }) exitWith {
        MCO_CURATOR_NextEventFlush = _now + 2;
        if (count MCO_CURATOR_DirtyMarkers > 0) then {
            private _dirtyKeys = (keys MCO_CURATOR_DirtyMarkers) select [0, 25];
            { MCO_CURATOR_DirtyMarkers deleteAt _x; } forEach _dirtyKeys;
            {
                private _sm = [_x, -1, "", false] call MCO_CURATOR_SerializeMarker;
                if (!isNil "_sm") then {
                    ["marker_set", _sm] call mco_curator_fnc_enqueueEvent;
                } else {
                    ["marker_del", createHashMapFromArray [["id", _x]]] call mco_curator_fnc_enqueueEvent;
                };
            } forEach _dirtyKeys;
        };
        if (count MCO_CURATOR_Events > 0) then {
            private _evCopy = +MCO_CURATOR_Events;
            MCO_CURATOR_Events = [];
            [createHashMapFromArray [
                ["k", "events"],
                ["t", _now],
                ["ev", _evCopy]
            ]] call mco_curator_fnc_sendPacket;
        };
    };

    // Slot priority 4: Continue active Slice B 5-group sweep
    if (count MCO_CURATOR_ActiveSliceB > 0) exitWith {
        private _chunk = MCO_CURATOR_ActiveSliceB select [0, 5];
        MCO_CURATOR_ActiveSliceB deleteRange [0, (count _chunk) min 5];
        private _isFinal = (count MCO_CURATOR_ActiveSliceB == 0);
        [_chunk, MCO_CURATOR_ActiveSweepId, _isFinal] call mco_curator_fnc_sliceB;
    };

    // Slot priority 5: Schedule Slice A (every 8s)
    if (_now >= MCO_CURATOR_NextSliceA) exitWith {
        MCO_CURATOR_NextSliceA = _now + 8;
        call mco_curator_fnc_sliceA;
    };

    // Slot priority 6: Start Slice B sweep (every 30s)
    if (_now >= MCO_CURATOR_NextSliceB) exitWith {
        MCO_CURATOR_NextSliceB = _now + 30;
        MCO_CURATOR_SweepId = MCO_CURATOR_SweepId + 1;
        MCO_CURATOR_ActiveSweepId = MCO_CURATOR_SweepId;
        MCO_CURATOR_ActiveSliceB = allGroups select {
            (side _x in [east, independent, civilian])
            && { (count units _x > 0) || { ((_x getVariable ["mco_curator_gid", -1]) >= 0) && { !(_x getVariable ["mco_curator_deadSent", false]) } } }
        };
    };

    // Slot priority 7: Schedule Slice C (every 50s)
    if (_now >= MCO_CURATOR_NextSliceC) exitWith {
        MCO_CURATOR_NextSliceC = _now + 50;
        call mco_curator_fnc_sliceC;
    };
}, 0.25, []] call CBA_fnc_addPerFrameHandler;

diag_log "[MCO CURATOR] Initialized server telemetry & single-slot frame budgeter.";
