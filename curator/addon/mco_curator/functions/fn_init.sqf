if (!isServer) exitWith {};
if (!isNil "MCO_CURATOR_INIT_DONE") exitWith {};
MCO_CURATOR_INIT_DONE = true;

MCO_CURATOR_NextGid = 1;
MCO_CURATOR_NextUid = 1;
MCO_CURATOR_OrdSeq = 0;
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
MCO_CURATOR_LethalWepCache = createHashMap;
MCO_CURATOR_RealTurretWepCache = createHashMap;
MCO_CURATOR_RadioItemCache = createHashMap;
MCO_CURATOR_LrPackCache = createHashMap;
MCO_CURATOR_MgWepCache = createHashMap;
MCO_CURATOR_SentClassNames = createHashMap;
MCO_CURATOR_PendingClassNames = createHashMap;
MCO_CURATOR_OrdThrottle = createHashMap;
MCO_CURATOR_OrdCache = createHashMap;
MCO_CURATOR_VehOrdTypeCache = createHashMap;
MCO_CURATOR_FastGids = createHashMap;
MCO_CURATOR_LastGroupTdir = createHashMap;
MCO_CURATOR_SliceMTick = 0;
MCO_CURATOR_SliceMCursor = 0;
MCO_CURATOR_FastPlayers = createHashMap;
MCO_CURATOR_LastPlayerDir = createHashMap;
MCO_CURATOR_LastSliceATime = -99;
MCO_CURATOR_ZeusThrottle = createHashMap;
MCO_CURATOR_DirtyMarkers = createHashMap;
MCO_CURATOR_TaskStates = createHashMap;
MCO_CURATOR_LastBlast = [[0, 0, 0], -99];
MCO_CURATOR_BlastSeq = 0;
MCO_CURATOR_LastRunId = missionNamespace getVariable ["MCO_OP_RunId", -1];
MCO_CURATOR_SweepId = 0;
MCO_CURATOR_NextSliceA = CBA_missionTime + 4;
MCO_CURATOR_NextSliceB = CBA_missionTime + 10;
MCO_CURATOR_NextSliceC = CBA_missionTime + 20;
MCO_CURATOR_NextSliceM = CBA_missionTime + 2;
MCO_CURATOR_NextEventFlush = CBA_missionTime + 1;
MCO_CURATOR_NextTaskCheck = CBA_missionTime + 4;
MCO_CURATOR_ActiveSliceB = [];
MCO_CURATOR_ActiveSweepId = 0;
MCO_CURATOR_ScanPending = true;
MCO_CURATOR_ScanTok = 0;

// Authoritative omitted defaults for slice_a & slice_b (also recorded in scan_meta.defaults)
MCO_CURATOR_SliceADefaults = createHashMapFromArray [
    ["a", true],
    ["u", false],
    ["ca", false],
    ["bv", 6],
    ["bl", 0],
    ["ow", 0],
    ["fr", false],
    ["lm", false],
    ["pn", 0],
    ["md", 0],
    ["sp", 0],
    ["vh", ""],
    ["vid", ""],
    ["vd", 0],
    ["vf", 0],
    ["spc", false],
    ["tm", "MAIN"]
];
MCO_CURATOR_SliceBDefaults = createHashMapFromArray [
    ["uc", 0],
    ["cap", 0],
    ["b", "AWARE"],
    ["lk", false],
    ["lkr", ""],
    ["lt", ""],
    ["ut", ""],
    ["vc", ""],
    ["vk", ""],
    ["lrp", false],
    ["srr", true],
    ["vr", false],
    ["nvg", false],
    ["at", false],
    ["vmob", true],
    ["vgun", true],
    ["ma", -1],
    ["mt", []],
    ["qt", false],
    ["orig", "mission"],
    ["mr", ""],
    ["fcoef", -1],
    ["k", []]
];
MCO_CURATOR_StripDefaults = {
    params ["_row", "_defaults"];
    {
        if (_x in _row && { (_row get _x) isEqualTo _y }) then {
            _row deleteAt _x;
        };
    } forEach _defaults;
    _row
};

// Shared server-side helpers (single source of truth across scan, slice, assignGid, and actions)
MCO_CURATOR_EnemySides = {
    [east, independent] select { (_x getFriend west) < 0.6 }
};

MCO_CURATOR_IsSkipGroup = {
    params ["_grp"];
    if (isNull _grp) exitWith { true };
    private _sd = side _grp;
    if !(_sd in [west, east, independent, civilian]) exitWith { true };
    if (({ isPlayer _x } count units _grp) > 0) exitWith { true };
    private _skip = false;
    if (_sd == west) then {
        private _alive = (units _grp) select { alive _x };
        if (count _alive == 1) then {
            private _v = vehicle (_alive select 0);
            if (
                (_v isNotEqualTo (_alive select 0))
                && { unitIsUAV _v }
                && { _v isKindOf "StaticWeapon" }
                && { surfaceIsWater (getPosASL _v) }
            ) then {
                _skip = true;
            };
        };
    };
    _skip
};

MCO_CURATOR_AssignUid = {
    params ["_u"];
    if (isNull _u) exitWith { -1 };
    private _uid = _u getVariable ["mco_curator_uid", -1];
    if (_uid < 0) then {
        isNil {
            _uid = _u getVariable ["mco_curator_uid", -1];
            if (_uid < 0) then {
                _uid = MCO_CURATOR_NextUid;
                MCO_CURATOR_NextUid = _uid + 1;
                _u setVariable ["mco_curator_uid", _uid];
            };
        };
    };
    _uid
};

MCO_CURATOR_VecDir = {
    params ["_vec", ["_fallback", 0]];
    private _vx = _vec param [0, 0];
    private _vy = _vec param [1, 0];
    if (_vx == 0 && { _vy == 0 }) exitWith { round _fallback };
    round ((((_vx atan2 _vy) + 360) mod 360))
};

MCO_CURATOR_TurretDir = {
    params ["_v"];
    if (isNull _v || { _v isKindOf "Plane" }) exitWith { -1 };
    private _isRealWep = {
        params ["_wn"];
        if !(_wn isEqualType "" && { _wn != "" }) exitWith { false };
        if (_wn in MCO_CURATOR_RealTurretWepCache) exitWith { MCO_CURATOR_RealTurretWepCache get _wn };
        private _ok = false;
        if !(
            (_wn isKindOf ["CarHorn", configFile >> "CfgWeapons"])
            || { _wn isKindOf ["CMFlareLauncher", configFile >> "CfgWeapons"] }
            || { _wn isKindOf ["SmokeLauncher", configFile >> "CfgWeapons"] }
        ) then {
            private _wl = toLowerANSI _wn;
            _ok = !("mastersafe" in _wl) && { !("horn" in _wl) } && { !("fakeweapon" in _wl) };
        };
        MCO_CURATOR_RealTurretWepCache set [_wn, _ok];
        _ok
    };
    private _w = _v currentWeaponTurret [0];
    if !([_w] call _isRealWep) then {
        _w = "";
        {
            if ([_x] call _isRealWep) exitWith { _w = _x; };
        } forEach (_v weaponsTurret [0]);
    };
    if (_w == "") exitWith { -1 };
    private _wd = _v weaponDirection _w;
    if !(_wd isEqualType [] && { count _wd >= 2 } && { ((_wd select 0) != 0) || { (_wd select 1) != 0 } }) exitWith { -1 };
    [_wd, getDir _v] call MCO_CURATOR_VecDir
};

MCO_CURATOR_IsLethalWeapon = {
    params ["_wn"];
    if !(_wn isEqualType "" && { _wn != "" }) exitWith { false };
    if (_wn in ["Throw", "Put"]) exitWith { false };
    if (_wn in MCO_CURATOR_LethalWepCache) exitWith { MCO_CURATOR_LethalWepCache get _wn };
    private _cfg = configFile >> "CfgWeapons" >> _wn;
    private _ok = false;
    if (isClass _cfg) then {
        private _wType = getNumber (_cfg >> "type");
        private _wl = toLowerANSI _wn;
        private _bad = (_wType == 4096)
            || { _wn isKindOf ["Binocular", configFile >> "CfgWeapons"] }
            || { _wn isKindOf ["CarHorn", configFile >> "CfgWeapons"] }
            || { _wn isKindOf ["CMFlareLauncher", configFile >> "CfgWeapons"] }
            || { _wn isKindOf ["SmokeLauncher", configFile >> "CfgWeapons"] }
            || { _wn isKindOf ["ACE_ItemCore", configFile >> "CfgWeapons"] }
            || { "mastersafe" in _wl }
            || { "horn" in _wl }
            || { "fakeweapon" in _wl };
        if (!_bad) then {
            _ok = (count (getArray (_cfg >> "magazines")) > 0) || { count (getArray (_cfg >> "magazineWell")) > 0 };
            if (!_ok) then {
                {
                    if (_x isEqualType "" && { _x != "this" }) then {
                        private _mc = _cfg >> _x;
                        if ((count (getArray (_mc >> "magazines")) > 0) || { count (getArray (_mc >> "magazineWell")) > 0 }) exitWith {
                            _ok = true;
                        };
                    };
                } forEach (getArray (_cfg >> "muzzles"));
            };
        };
    };
    MCO_CURATOR_LethalWepCache set [_wn, _ok];
    _ok
};

MCO_CURATOR_NoteClassName = {
    params ["_cls", ["_cfgRoot", ""]];
    if !(_cls isEqualType "" && { _cls != "" }) exitWith { "" };
    if (_cls in MCO_CURATOR_SentClassNames) exitWith { MCO_CURATOR_SentClassNames get _cls };
    if (_cls in MCO_CURATOR_PendingClassNames) exitWith { MCO_CURATOR_PendingClassNames get _cls };
    private _dn = "";
    private _roots = if (_cfgRoot != "") then { [_cfgRoot] } else { ["CfgWeapons", "CfgVehicles", "CfgMagazines"] };
    {
        private _c = configFile >> _x >> _cls;
        if (isClass _c) exitWith {
            _dn = getText (_c >> "displayName");
        };
    } forEach _roots;
    if (_dn != "") then {
        _dn = (_dn splitString (toString [160])) joinString " ";
        MCO_CURATOR_PendingClassNames set [_cls, _dn];
    };
    _dn
};

MCO_CURATOR_ResolveUnitWeapon = {
    params ["_u"];
    if (isNull _u) exitWith { "" };
    private _v = vehicle _u;
    if (_v isNotEqualTo _u) then {
        private _tp = _v unitTurret _u;
        private _vw = if !(_tp isEqualTo []) then { _v currentWeaponTurret _tp } else { currentWeapon _v };
        if (!([_vw] call MCO_CURATOR_IsLethalWeapon) && { !(_tp isEqualTo []) }) then {
            private _ws = _v weaponsTurret _tp;
            private _wIdx = _ws findIf { [_x] call MCO_CURATOR_IsLethalWeapon };
            if (_wIdx >= 0) then { _vw = _ws select _wIdx; };
        };
        if ([_vw] call MCO_CURATOR_IsLethalWeapon) exitWith {
            [typeOf _v, "CfgVehicles"] call MCO_CURATOR_NoteClassName;
            [_vw, "CfgWeapons"] call MCO_CURATOR_NoteClassName;
            format ["%1 (%2)", typeOf _v, _vw]
        };
        ""
    } else {
        private _cw = currentWeapon _u;
        if ([_cw] call MCO_CURATOR_IsLethalWeapon) exitWith {
            [_cw, "CfgWeapons"] call MCO_CURATOR_NoteClassName;
            _cw
        };
        ""
    }
};

MCO_CURATOR_SerializeUnits = {
    params ["_alive", "_ldr"];
    private _unitsArr = [];
    private _uCap = (count _alive) min 24;
    for "_ui" from 0 to (_uCap - 1) do {
        private _eu = _alive select _ui;
        private _ep = getPosASL _eu;
        private _euInVeh = (vehicle _eu) isNotEqualTo _eu;
        private _eDir = if (_euInVeh) then { round (getDir (vehicle _eu)) } else { [eyeDirection _eu, getDir _eu] call MCO_CURATOR_VecDir };
        private _eSt = if (_eu getVariable ["ace_captives_isHandcuffed", false]) then { 2 } else { if (_eu getVariable ["ACE_isUnconscious", false]) then { 1 } else { 0 } };
        private _eRole = "";
        if (_eu isEqualTo _ldr) then {
            _eRole = if (_euInVeh) then { "LV" } else { "L" };
        } else {
            if (_euInVeh) then {
                _eRole = "V";
            } else {
                if ((secondaryWeapon _eu) != "") then {
                    _eRole = "A";
                } else {
                    if ((_eu getUnitTrait "medic") || { (_eu getVariable ["ace_medical_medicClass", 0]) > 0 }) then {
                        _eRole = "M";
                    } else {
                        private _pwRaw = primaryWeapon _eu;
                        if (_pwRaw != "") then {
                            private _isMg = if (_pwRaw in MCO_CURATOR_MgWepCache) then {
                                MCO_CURATOR_MgWepCache get _pwRaw
                            } else {
                                private _pw = toLowerANSI _pwRaw;
                                private _m = ("lmg" in _pw) || { "mmg" in _pw } || { "m249" in _pw } || { "m240" in _pw } || { "pkm" in _pw } || { "pkp" in _pw } || { "rpk" in _pw } || { "mg3" in _pw };
                                MCO_CURATOR_MgWepCache set [_pwRaw, _m];
                                _m
                            };
                            if (_isMg) then {
                                _eRole = "G";
                            };
                        };
                    };
                };
            };
        };
        private _eUid = [_eu] call MCO_CURATOR_AssignUid;
        _unitsArr pushBack [round (_ep select 0), round (_ep select 1), _eDir, _eSt, _eRole, _eUid];
    };
    _unitsArr
};

MCO_CURATOR_HasLrPack = {
    params ["_u"];
    if (_u getVariable ["lambs_danger_dangerRadio", false]) exitWith { true };
    private _bp = backpack _u;
    if (_bp == "") exitWith { false };
    if (_bp in MCO_CURATOR_LrPackCache) exitWith { MCO_CURATOR_LrPackCache get _bp };
    private _ok = ("b_radiobag_01_" in (toLowerANSI _bp))
        || { getNumber (configFile >> "CfgVehicles" >> _bp >> "tf_hasLRradio") == 1 };
    MCO_CURATOR_LrPackCache set [_bp, _ok];
    _ok
};

MCO_CURATOR_HasSrRadio = {
    params ["_u"];
    (((assignedItems _u) + (items _u)) findIf {
        if (_x in MCO_CURATOR_RadioItemCache) then {
            MCO_CURATOR_RadioItemCache get _x
        } else {
            private _isRad = _x isKindOf ["ItemRadio", configFile >> "CfgWeapons"];
            MCO_CURATOR_RadioItemCache set [_x, _isRad];
            _isRad
        }
    }) >= 0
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
    private _now = CBA_missionTime;
    if (!_isPlayerShot && { (_now - (_unit getVariable ["mco_curator_lastShotT", -99])) < 2.5 }) exitWith {};
    if (
        _isPlayerShot
        && {
            private _lp = _unit getVariable ["mco_curator_lastPShot", []];
            !(_lp isEqualTo []) && { (_lp select 0) == _weapon } && { (_lp select 1) == _muzzle } && { (_now - (_lp select 2)) < 2.5 }
        }
    ) exitWith {};

    private _g = group _unit;
    private _gid = -1;
    private _uUid = -1;
    if (!_isPlayerShot) then {
        _gid = _g getVariable ["mco_curator_gid", -1];
        if (_gid < 0 && { !([_g] call MCO_CURATOR_IsSkipGroup) }) then {
            _gid = [_g, false] call mco_curator_fnc_assignGid;
        };
        if (_gid >= 0) then { _uUid = [_unit] call MCO_CURATOR_AssignUid; };
    };
    if (!_isPlayerShot && { _gid < 0 }) exitWith {
        _unit setVariable ["mco_curator_lastShotT", _now];
    };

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
    private _pos = getPosASL (if (_inVeh) then { _veh } else { _unit });
    private _shotDir = if (_inVeh) then {
        private _td = [_veh] call MCO_CURATOR_TurretDir;
        if (_td >= 0) then { _td } else { round (getDir _veh) }
    } else {
        [eyeDirection _unit, getDir _unit] call MCO_CURATOR_VecDir
    };

    private _pUid = "";
    private _pBlocked = false;
    if (_isPlayerShot) then {
        _pUid = getPlayerUID _unit;
        private _loud = if (_heavy) then { "h" } else { if (_sup) then { "s" } else { "l" } };
        private _key = format ["p_%1_%2", if (_pUid != "") then { _pUid } else { name _unit }, _loud];
        _unit setVariable ["mco_curator_lastPShot", [_weapon, _muzzle, _now]];
        if ((_now - (MCO_CURATOR_ShotThrottle getOrDefault [_key, -99])) < 2.5) then {
            _pBlocked = true;
        } else {
            MCO_CURATOR_ShotThrottle set [_key, _now];
        };
    } else {
        _unit setVariable ["mco_curator_lastShotT", _now];
    };
    if (_pBlocked) exitWith {};

    private _data = createHashMapFromArray [
        ["player", _isPlayerShot],
        ["sup", _sup],
        ["heavy", _heavy],
        ["dir", _shotDir],
        ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
    ];
    if (_isPlayerShot) then {
        _data set ["uid", _pUid];
        _data set ["name", name _unit];
    } else {
        _data set ["gid", _gid];
        _data set ["side", str (side _g)];
        if (_uUid >= 0) then { _data set ["u_id", _uUid]; };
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

MCO_CURATOR_BindDelayedOrd = {
    params ["_proj", "_meta", ["_fallbackS", 6]];
    private _state = [false, _meta];
    _proj setVariable ["mco_curator_ordState", _state];
    _proj addEventHandler ["Explode", {
        params ["_p", "_pos"];
        private _st = _p getVariable ["mco_curator_ordState", []];
        if (_st isEqualTo [] || { _st select 0 }) exitWith {};
        _st set [0, true];
        private _m = _st select 1;
        if (_pos isEqualType [] && { count _pos >= 2 } && { ((_pos select 0) != 0) || { (_pos select 1) != 0 } }) then {
            _m set ["pos", [round (_pos select 0), round (_pos select 1), round (_pos param [2, 0])]];
        };
        ["ordnance", _m] call mco_curator_fnc_enqueueEvent;
    }];
    _proj addEventHandler ["Deleted", {
        params ["_p"];
        private _st = _p getVariable ["mco_curator_ordState", []];
        if (_st isEqualTo [] || { _st select 0 }) exitWith {};
        _st set [0, true];
        private _m = _st select 1;
        private _lp = getPosASL _p;
        if ((_lp select 0) != 0 || { (_lp select 1) != 0 }) then {
            _m set ["pos", [round (_lp select 0), round (_lp select 1), round (_lp select 2)]];
        };
        ["ordnance", _m] call mco_curator_fnc_enqueueEvent;
    }];
    [{
        params ["_pr", "_st"];
        if (_st select 0) exitWith {};
        _st set [0, true];
        private _m = _st select 1;
        if (!isNull _pr) then {
            private _lp = getPosASL _pr;
            if ((_lp select 0) != 0 || { (_lp select 1) != 0 }) then {
                _m set ["pos", [round (_lp select 0), round (_lp select 1), round (_lp select 2)]];
            };
        };
        ["ordnance", _m] call mco_curator_fnc_enqueueEvent;
    }, [_proj, _state], _fallbackS] call CBA_fnc_waitAndExecute;
};

MCO_CURATOR_BindOrdImpact = {
    params ["_p", "_oid"];
    _p setVariable ["mco_curator_oid", _oid];
    _p addEventHandler ["Explode", {
        params ["_pr", "_pos"];
        private _id = _pr getVariable ["mco_curator_oid", -1];
        if (_id < 0) exitWith {};
        _pr setVariable ["mco_curator_oid", -1];
        ["ord_impact", createHashMapFromArray [
            ["oid", _id],
            ["pos", [round (_pos select 0), round (_pos select 1), round (_pos param [2, 0])]]
        ]] call mco_curator_fnc_enqueueEvent;
    }];
    _p addEventHandler ["Deleted", {
        params ["_pr"];
        private _id = _pr getVariable ["mco_curator_oid", -1];
        if (_id < 0) exitWith {};
        _pr setVariable ["mco_curator_oid", -1];
        private _lp = getPosASL _pr;
        if ((_lp select 0) != 0 || { (_lp select 1) != 0 }) then {
            ["ord_impact", createHashMapFromArray [
                ["oid", _id],
                ["pos", [round (_lp select 0), round (_lp select 1), round (_lp select 2)]]
            ]] call mco_curator_fnc_enqueueEvent;
        };
    }];
};

MCO_CURATOR_EmitOrdnance = {
    params ["_unit", "_ammo", "_proj", ["_veh", objNull]];
    if (_ammo == "") exitWith {};
    private _isAirVeh = false;
    private _isMortarVeh = false;
    private _cacheKey = _ammo;
    if (!isNull _veh) then {
        private _vt = typeOf _veh;
        private _vFlags = MCO_CURATOR_VehOrdTypeCache getOrDefault [_vt, []];
        if (_vFlags isEqualTo []) then {
            _vFlags = [_veh isKindOf "Air", _veh isKindOf "StaticMortar"];
            MCO_CURATOR_VehOrdTypeCache set [_vt, _vFlags];
        };
        _isAirVeh = _vFlags select 0;
        _isMortarVeh = _vFlags select 1;
        if (_isAirVeh) then { _cacheKey = "A_" + _ammo; } else {
            if (_isMortarVeh) then { _cacheKey = "M_" + _ammo; };
        };
    };
    private _cached = MCO_CURATOR_OrdCache getOrDefault [_cacheKey, []];
    if (_cached isEqualTo []) then {
        private _al = toLowerANSI _ammo;
        private _cfg = configFile >> "CfgAmmo" >> _ammo;
        private _artyLock = getNumber (_cfg >> "artilleryLock") == 1;
        private _sim = toLowerANSI (getText (_cfg >> "simulation"));
        private _isSubBullet = _ammo isKindOf "SubmunitionBullet";
        private _hasSub = (_ammo isKindOf "SubmunitionBase") || { _ammo isKindOf "ShotDeployCore" };
        private _subRaw = "";
        if (_hasSub) then {
            _subRaw = getText (_cfg >> "submunitionAmmo");
            if (_subRaw == "") then {
                private _subArr = getArray (_cfg >> "submunitionAmmo");
                if !(_subArr isEqualTo []) then {
                    private _s0 = _subArr select 0;
                    if (_s0 isEqualType "") then { _subRaw = _s0; };
                };
            };
        };
        private _isIgnored =
            (_sim == "shotcm")
            || { _ammo isKindOf "FlareCountermeasure" }
            || { _ammo isKindOf "IRStrobeBase" }
            || { _ammo isKindOf "GrenadeHand_stone" };
        private _isStunOrIncend =
            (_ammo isKindOf "ACE_G_M84")
            || { _ammo isKindOf "ACE_G_M14" }
            || { _ammo isKindOf "IncinerateShell" };
        private _isFlare = (!_isIgnored) && {
            (_ammo isKindOf "FlareCore")
            || { _ammo isKindOf "Chemlight_base" }
            || { _ammo isKindOf "ACE_G_Handflare_White" }
        };
        private _isSmoke = (!_isIgnored && { !_isFlare } && { !_isStunOrIncend }) && {
            (_ammo isKindOf "SmokeShell")
            || { _subRaw != "" && { _subRaw isKindOf "SmokeShell" } }
        };
        private _isMortar = (!_isIgnored && { !_isSmoke } && { !_isFlare } && { !_isStunOrIncend } && { !_isSubBullet }) && {
            _artyLock
            || { _isMortarVeh && { !(_ammo isKindOf "BulletCore") } }
        };
        private _isBomb = (!_isIgnored && { !_isSmoke } && { !_isFlare } && { !_isMortar }) && {
            (_ammo isKindOf "BombCore") || { _ammo isKindOf "LaserBombCore" }
            || { _subRaw != "" && { (_subRaw isKindOf "BombCore") || { _subRaw isKindOf "LaserBombCore" } } }
        };
        private _isRocket = (!_isIgnored && { !_isSmoke } && { !_isFlare } && { !_isMortar } && { !_isBomb }) && {
            (_ammo isKindOf "RocketCore") || { _ammo isKindOf "MissileCore" }
            || { _subRaw != "" && { (_subRaw isKindOf "RocketCore") || { _subRaw isKindOf "MissileCore" } } }
        };
        private _isShell = (!_isIgnored && { !_isSmoke } && { !_isFlare } && { !_isMortar } && { !_isBomb } && { !_isRocket }) && {
            (_ammo isKindOf "ShellCore") || { _ammo isKindOf "ShellBase" }
            || { _subRaw != "" && { (_subRaw isKindOf "ShellCore") || { _subRaw isKindOf "ShellBase" } } }
        };
        private _subIndHit = if (_subRaw != "") then { getNumber (configFile >> "CfgAmmo" >> _subRaw >> "indirectHit") } else { 0 };
        private _isAirCannon = (!_isIgnored && { !_isSmoke } && { !_isFlare } && { !_isMortar } && { !_isBomb } && { !_isRocket } && { !_isShell }) && {
            _isAirVeh && { !("minigun" in _al) } && {
                (_isSubBullet && { _subIndHit >= 2.5 || { "gatling" in _al } || { "20mm" in _al } || { "25mm" in _al } || { "30mm" in _al } })
                || { (getNumber (_cfg >> "indirectHit") >= 4) && { getNumber (_cfg >> "indirectHitRange") >= 1.5 } }
            }
        };
        private _isGren = (!_isIgnored && { !_isSmoke } && { !_isFlare } && { !_isMortar } && { !_isBomb } && { !_isRocket } && { !_isShell } && { !_isAirCannon }) && {
            _isStunOrIncend || { _ammo isKindOf "Grenade" } || { _ammo isKindOf "GrenadeCore" }
        };
        private _k = if (_isFlare) then { "flare" } else {
            if (_isSmoke) then { "smoke" } else {
                if (_isMortar) then { "mortar" } else {
                    if (_isBomb) then { "bomb" } else {
                        if (_isRocket) then { "rocket" } else {
                            if (_isShell) then { "shell" } else {
                                if (_isAirCannon) then { "cannon" } else {
                                    if (_isGren) then { "grenade" } else { "" }
                                }
                            }
                        }
                    }
                }
            }
        };
        private _col = "white";
        if (_k in ["smoke", "flare"]) then {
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
        };
        _cached = [_k, _hasSub, _artyLock, _col];
        MCO_CURATOR_OrdCache set [_cacheKey, _cached];
    };
    _cached params ["_kind", "_hasSub", "_artyLock", "_col"];
    if (_kind == "") exitWith {};

    private _p0 = getPosASL (if (!isNull _veh) then { _veh } else { _unit });
    private _dir = if (!isNull _proj) then { round (getDir _proj) } else { if (!isNull _veh) then { round (getDir _veh) } else { [eyeDirection _unit, getDir _unit] call MCO_CURATOR_VecDir } };
    private _g = group _unit;
    private _ogid = -1;
    private _oNow = CBA_missionTime;
    if !(isPlayer _unit) then {
        _ogid = _g getVariable ["mco_curator_gid", -1];
        if (_ogid < 0 && { !([_g] call MCO_CURATOR_IsSkipGroup) }) then {
            _ogid = [_g, false] call mco_curator_fnc_assignGid;
        };
        private _okKey = format ["%1_%2", _g, _kind];
        if ((_oNow - (MCO_CURATOR_OrdThrottle getOrDefault [_okKey, -99])) < 2) exitWith { _kind = ""; };
        MCO_CURATOR_OrdThrottle set [_okKey, _oNow];
    } else {
        if (_kind == "cannon") then {
            private _pkKey = format ["p_%1_cannon", getPlayerUID _unit];
            if ((_oNow - (MCO_CURATOR_OrdThrottle getOrDefault [_pkKey, -99])) < 1.5) exitWith { _kind = ""; };
            MCO_CURATOR_OrdThrottle set [_pkKey, _oNow];
        };
    };
    if (_kind == "") exitWith {};
    private _by = if (isPlayer _unit) then { name _unit } else { if (_ogid >= 0) then { format ["G%1", _ogid] } else { str (side _g) } };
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
    if (_isAirVeh) then { _meta set ["air", true]; };
    if (isPlayer _unit) then {
        _meta set ["uid", getPlayerUID _unit];
    } else {
        if (_ogid >= 0) then { _meta set ["gid", _ogid]; };
    };

    if ((_kind in ["smoke", "flare", "grenade"]) && { !isNull _proj }) then {
        private _fallbackS = if (_artyLock || { _isMortarVeh }) then { 50 } else { 6 };
        [_proj, _meta, _fallbackS] call MCO_CURATOR_BindDelayedOrd;
    } else {
        if (_kind in ["mortar", "rocket", "shell", "bomb", "cannon"] && { !isNull _proj }) then {
            MCO_CURATOR_OrdSeq = MCO_CURATOR_OrdSeq + 1;
            private _oid = MCO_CURATOR_OrdSeq;
            _meta set ["oid", _oid];
            if (_hasSub) then {
                _proj addEventHandler ["SubmunitionCreated", {
                    params ["_projectile", "_sub"];
                    private _id = _projectile getVariable ["mco_curator_oid", -1];
                    if (_id < 0 || { isNull _sub }) exitWith {};
                    _projectile setVariable ["mco_curator_oid", -1];
                    [_sub, _id] call MCO_CURATOR_BindOrdImpact;
                }];
            };
            [_proj, _oid] call MCO_CURATOR_BindOrdImpact;
        };
        ["ordnance", _meta] call mco_curator_fnc_enqueueEvent;
    };
};

// Helper: Lightweight 2s motion/turret pulse (vehicles, air, capped round-robin active foot squads, moving/turning players)
MCO_CURATOR_EmitFastMovers = {
    private _nowM = CBA_missionTime;
    MCO_CURATOR_SliceMTick = MCO_CURATOR_SliceMTick + 1;
    private _specUnits = if (!isNil "ace_spectator_fnc_players") then { call ace_spectator_fnc_players } else { [] };
    private _activePlayers = (call BIS_fnc_listPlayers) select { !isNull _x && { alive _x } && { !(_x in _specUnits) } };
    private _playerPos = _activePlayers apply { getPosASL _x };

    private _gArr = [];
    private _seenFast = createHashMap;
    private _allG = allGroups;
    private _nGrps = count _allG;
    private _startIdx = if (_nGrps > 0) then { MCO_CURATOR_SliceMCursor mod _nGrps } else { 0 };
    private _footEmitted = 0;
    private _footMax = 6;
    private _cursorMoved = false;
    for "_gi" from 0 to (_nGrps - 1) do {
        private _idx = (_startIdx + _gi) mod _nGrps;
        private _grp = _allG select _idx;
        private _sd = side _grp;
        if !(_sd in [west, east, independent, civilian]) then { continue };
        private _units = units _grp;
        if (_units isEqualTo []) then { continue };
        private _ldr = leader _grp;
        if (isNull _ldr || { isPlayer _ldr }) then { continue };
        private _gid = _grp getVariable ["mco_curator_gid", -1];
        private _wasFast = (_gid >= 0) && { _gid in MCO_CURATOR_FastGids };
        private _v = vehicle _ldr;
        private _inVeh = _v isNotEqualTo _ldr;

        // Fast-skip idle/out-of-budget foot squads before allocating _alive or scanning StaticWeapon
        if (!_inVeh && { !_wasFast } && { count _units > 3 }) then {
            if (_sd == civilian || { _footEmitted >= _footMax } || { _playerPos isEqualTo [] }) then { continue };
            if ((_nowM - (_grp getVariable ["mco_curator_lastM", -99])) < 3.5) then { continue };
        };

        if ([_grp] call MCO_CURATOR_IsSkipGroup) then { continue };
        private _alive = _units select { alive _x };
        if (_alive isEqualTo []) then { continue };
        if (_inVeh || { count _alive <= 2 }) then {
            private _swIdx = _alive findIf { (vehicle _x) isNotEqualTo _x && { (vehicle _x) isKindOf "StaticWeapon" } };
            if (_swIdx >= 0) then {
                private _swVeh = vehicle (_alive select _swIdx);
                private _allStatic = ({ (vehicle _x) isKindOf "StaticWeapon" } count _alive) == count _alive;
                if (_allStatic || { ((vehicle _ldr) isKindOf "StaticWeapon") } || { count _alive <= 2 && { _ldr distance2D _swVeh < 25 } }) then {
                    _v = _swVeh;
                    _inVeh = _v isNotEqualTo _ldr;
                };
            };
        };
        private _isAir = _inVeh && { _v isKindOf "Air" };
        private _isFast = _isAir || { _inVeh && { abs (speed _v) > 3 } };
        private _beh = behaviour _ldr;

        private _tDir = -1;
        private _tDirTurn = false;
        if (_inVeh) then {
            _tDir = [_v] call MCO_CURATOR_TurretDir;
            if (_tDir >= 0 && { _gid >= 0 }) then {
                private _lastTd = MCO_CURATOR_LastGroupTdir getOrDefault [_gid, -1];
                if (_lastTd < 0) then {
                    MCO_CURATOR_LastGroupTdir set [_gid, _tDir];
                } else {
                    private _tdDelta = abs (((_tDir - _lastTd + 540) mod 360) - 180);
                    _tDirTurn = (_tdDelta >= 10) || { (_beh == "COMBAT") && { _tdDelta >= 5 } };
                };
            };
        };

        private _isActiveFoot = false;
        private _mot = if (_inVeh) then { _v } else { _ldr };
        private _vel = [0, 0, 0];
        private _vx = 0;
        private _vy = 0;
        private _velRead = false;
        if (
            !_inVeh
            && { !_wasFast }
            && { _sd != civilian }
            && { _footEmitted < _footMax }
            && { !(_playerPos isEqualTo []) }
            && { (_nowM - (_grp getVariable ["mco_curator_lastM", -99])) >= 3.5 }
        ) then {
            if (_beh == "COMBAT") then {
                if ((_playerPos findIf { _ldr distance2D _x <= 1200 }) >= 0) then {
                    _isActiveFoot = true;
                };
            } else {
                _vel = velocity _mot;
                _vx = round ((_vel select 0) * 10) / 10;
                _vy = round ((_vel select 1) * 10) / 10;
                _velRead = true;
                if ((abs _vx >= 0.35 || { abs _vy >= 0.35 }) && { (_playerPos findIf { _ldr distance2D _x <= 600 }) >= 0 }) then {
                    _isActiveFoot = true;
                };
            };
        };

        if (!_isFast && { !_wasFast } && { !_tDirTurn } && { !_isActiveFoot }) then { continue };
        if (_gid < 0) then {
            _gid = [_grp, false] call mco_curator_fnc_assignGid;
            if (_gid < 0) then { continue };
        };
        if (_isActiveFoot) then {
            _footEmitted = _footEmitted + 1;
            _grp setVariable ["mco_curator_lastM", _nowM];
            if (_footEmitted >= _footMax && { !_cursorMoved }) then {
                MCO_CURATOR_SliceMCursor = (_idx + 1) mod _nGrps;
                _cursorMoved = true;
            };
        };
        private _pos = getPosASL _mot;
        if (!_velRead) then {
            _vel = velocity _mot;
            _vx = round ((_vel select 0) * 10) / 10;
            _vy = round ((_vel select 1) * 10) / 10;
        };
        private _row = createHashMapFromArray [
            ["gid", _gid],
            ["sd", str _sd],
            ["fac", faction _ldr],
            ["n", count _alive],
            ["p", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]],
            ["dir", if (_inVeh) then { round (getDir _v) } else { [eyeDirection _ldr, getDir _ldr] call MCO_CURATOR_VecDir }],
            ["vc", if (_inVeh) then { typeOf _v } else { "" }],
            ["b", _beh]
        ];
        if (_inVeh) then {
            [typeOf _v, "CfgVehicles"] call MCO_CURATOR_NoteClassName;
            _row set ["vid", netId _v];
        } else {
            _row set ["u", [_alive, _ldr] call MCO_CURATOR_SerializeUnits];
        };
        if (_isFast) then {
            if (abs _vx >= 0.2 || { abs _vy >= 0.2 }) then { _row set ["v", [_vx, _vy]]; };
            MCO_CURATOR_FastGids set [_gid, _grp];
            _seenFast set [_gid, true];
        } else {
            if (_wasFast) then {
                _row set ["v", [0, 0]];
                MCO_CURATOR_FastGids deleteAt _gid;
                _seenFast set [_gid, true];
            } else {
                if (_isActiveFoot && { abs _vx >= 0.2 || { abs _vy >= 0.2 } }) then {
                    _row set ["v", [_vx, _vy]];
                };
            };
        };
        if (_tDir >= 0) then {
            _row set ["tdir", _tDir];
            MCO_CURATOR_LastGroupTdir set [_gid, _tDir];
        } else {
            MCO_CURATOR_LastGroupTdir deleteAt _gid;
        };
        _gArr pushBack _row;
    };

    private _staleFast = [];
    {
        if !(_x in _seenFast) then {
            _staleFast pushBack _x;
            if (isNull _y || { ({ alive _x } count units _y) == 0 }) then {
                if (!isNull _y) then { _y setVariable ["mco_curator_deadSent", true]; };
                MCO_CURATOR_LastGroupTdir deleteAt _x;
                _gArr pushBack (createHashMapFromArray [["gid", _x], ["n", 0]]);
            };
        };
    } forEach MCO_CURATOR_FastGids;
    { MCO_CURATOR_FastGids deleteAt _x; } forEach _staleFast;

    private _pArr = [];
    if ((CBA_missionTime - MCO_CURATOR_LastSliceATime) >= 0.75) then {
        private _seenFastP = createHashMap;
        {
            private _pUid = getPlayerUID _x;
            private _pv = vehicle _x;
            private _pInVeh = _pv isNotEqualTo _x;
            private _pmot = if (_pInVeh) then { _pv } else { _x };
            private _pvel = velocity _pmot;
            private _pvx = round ((_pvel select 0) * 10) / 10;
            private _pvy = round ((_pvel select 1) * 10) / 10;
            private _pdir = if (_pInVeh) then { round (getDir _pv) } else { [eyeDirection _x, getDir _x] call MCO_CURATOR_VecDir };
            private _pUncon = _x getVariable ["ACE_isUnconscious", false];
            private _pFast = if (_pInVeh) then {
                (_pv isKindOf "Air") || { abs (speed _pv) > 3 }
            } else {
                (!_pUncon) && { (abs _pvx >= 0.35) || { abs _pvy >= 0.35 } }
            };
            private _pWasFast = _pUid in MCO_CURATOR_FastPlayers;
            private _lastDir = MCO_CURATOR_LastPlayerDir getOrDefault [_pUid, -999];
            private _pTurned = (!_pInVeh) && { !_pUncon } && { _lastDir >= 0 } && { abs (((_pdir - _lastDir + 540) mod 360) - 180) >= 18 };
            if (_pFast || { _pWasFast } || { _pTurned }) then {
                private _pp = getPosASL _pmot;
                private _ptd = if (_pInVeh) then { [_pv] call MCO_CURATOR_TurretDir } else { -1 };
                private _pr = createHashMapFromArray [
                    ["uid", _pUid],
                    ["n", name _x],
                    ["p", [round (_pp select 0), round (_pp select 1), round (_pp select 2)]],
                    ["dir", _pdir],
                    ["vh", if (_pInVeh) then { typeOf _pv } else { "" }],
                    ["vid", if (_pInVeh) then { netId _pv } else { "" }]
                ];
                if (_pFast) then {
                    if (abs _pvx >= 0.2 || { abs _pvy >= 0.2 }) then { _pr set ["v", [_pvx, _pvy]]; };
                    MCO_CURATOR_FastPlayers set [_pUid, true];
                } else {
                    if (_pWasFast) then {
                        _pr set ["v", [0, 0]];
                        MCO_CURATOR_FastPlayers deleteAt _pUid;
                    };
                };
                if (_ptd >= 0) then { _pr set ["tdir", _ptd]; };
                MCO_CURATOR_LastPlayerDir set [_pUid, _pdir];
                _pArr pushBack _pr;
            };
            _seenFastP set [_pUid, true];
        } forEach _activePlayers;
        private _staleFastP = (keys MCO_CURATOR_FastPlayers) select { !(_x in _seenFastP) };
        { MCO_CURATOR_FastPlayers deleteAt _x; } forEach _staleFastP;
    };

    if (!(_gArr isEqualTo []) || { !(_pArr isEqualTo []) }) then {
        private _mpkt = createHashMapFromArray [
            ["k", "slice_m"],
            ["t", CBA_missionTime],
            ["g", _gArr]
        ];
        if !(_pArr isEqualTo []) then { _mpkt set ["p", _pArr]; };
        [_mpkt] call mco_curator_fnc_sendPacket;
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
        MCO_CURATOR_SentClassNames = createHashMap;
        MCO_CURATOR_PendingClassNames = createHashMap;
        MCO_CURATOR_FastGids = createHashMap;
        MCO_CURATOR_LastGroupTdir = createHashMap;
        MCO_CURATOR_SliceMTick = 0;
        MCO_CURATOR_SliceMCursor = 0;
        MCO_CURATOR_FastPlayers = createHashMap;
        MCO_CURATOR_LastPlayerDir = createHashMap;
        MCO_CURATOR_LastSliceATime = -99;
        MCO_CURATOR_DirtyMarkers = createHashMap;
        MCO_CURATOR_TaskStates = createHashMap;
        MCO_CURATOR_NextSliceA = CBA_missionTime + 4;
        MCO_CURATOR_NextSliceB = CBA_missionTime + 10;
        MCO_CURATOR_NextSliceC = CBA_missionTime + 20;
        MCO_CURATOR_NextSliceM = CBA_missionTime + 2;
        MCO_CURATOR_NextTaskCheck = CBA_missionTime + 4;
    };
    private _q = MCO_CURATOR_WorkQueue;
    _q pushBack ["scan", ["meta", _isResync]];

    private _grps = allGroups select {
        !([_x] call MCO_CURATOR_IsSkipGroup) && { ({ alive _x } count units _x) > 0 }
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
        private _isPlayer = isPlayer _unit;
        // Skip Arma 3 player-disconnect phantom self-kills (unit moved to grpNull/UNKNOWN and self-damaged on disconnect)
        if (!_isPlayer && { _uSide == "UNKNOWN" } && { _gid < 0 } && { _killerUnit isEqualTo _unit }) exitWith {};
        private _kWep = "";
        if (!isNull _killerUnit) then {
            private _hitRec = _unit getVariable ["mco_curator_lastHitWep", []];
            if (count _hitRec >= 3 && { (_hitRec select 1) isEqualTo _killerUnit }) then {
                _kWep = _hitRec select 0;
            };
            if (_kWep == "") then {
                _kWep = [_killerUnit] call MCO_CURATOR_ResolveUnitWeapon;
            };
            if (_kWep == "" && { _killerUnit isNotEqualTo _unit }) then {
                private _lastL = _killerUnit getVariable ["mco_curator_lastLethalWep", []];
                if (count _lastL >= 2 && { (CBA_missionTime - (_lastL select 1)) <= 180 }) then {
                    _kWep = _lastL select 0;
                };
            };
        };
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
        if (_isPlayer) then {
            _evData set ["uid", getPlayerUID _unit];
        } else {
            private _vUid = _unit getVariable ["mco_curator_uid", -1];
            if (_vUid >= 0) then { _evData set ["u_id", _vUid]; };
        };
        if (!isNull _killerUnit && { !_kPlayer }) then {
            private _kGrp = group _killerUnit;
            private _kGid = _kGrp getVariable ["mco_curator_gid", -1];
            if (_kGid < 0 && { alive _killerUnit } && { !([_kGrp] call MCO_CURATOR_IsSkipGroup) }) then {
                _kGid = [_kGrp, false] call mco_curator_fnc_assignGid;
            };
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
                private _bCls = typeOf _unit;
                [_bCls, "CfgVehicles"] call MCO_CURATOR_NoteClassName;
                private _bData = createHashMapFromArray [
                    ["id", _bid],
                    ["cls", _bCls],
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

// 2. ACE global events (unconscious, captives, wound weapon attribution)
["ace_medical_woundReceived", {
    params ["_unit", "", "_shooter", "_ammo"];
    if (!isServer || { isNull _unit } || { !(_unit isKindOf "CAManBase") }) exitWith {};
    private _inst = _unit getVariable ["ace_medical_lastInstigator", objNull];
    if (isNull _inst) then { _inst = _shooter; };
    if (isNull _inst || { _inst isEqualTo _unit }) exitWith {};
    if !(_ammo isEqualType "") then { _ammo = ""; };
    if (_ammo in ["", "falling", "drowning", "fire", "unknown"]) exitWith {};
    private _wep = "";
    if (_ammo in ["collision", "vehiclecrash", "vehiclehit"]) then {
        private _sv = if (_shooter isKindOf "AllVehicles" && { !(_shooter isKindOf "CAManBase") }) then { _shooter } else { vehicle _inst };
        if (!isNull _sv && { !(_sv isKindOf "CAManBase") }) then {
            _wep = typeOf _sv;
            [_wep, "CfgVehicles"] call MCO_CURATOR_NoteClassName;
        };
    } else {
        private _nowW = CBA_missionTime;
        private _fa = _inst getVariable ["mco_curator_firedAmmo", nil];
        if (!isNil "_fa" && { _ammo in _fa }) then {
            (_fa get _ammo) params ["_fw", "_ft"];
            if ((_nowW - _ft) <= 60) then { _wep = _fw; };
        };
        if (_wep == "" && { "frag" in (toLowerANSI _ammo) }) then {
            private _le = _inst getVariable ["mco_curator_lastExpWep", []];
            if (count _le >= 2 && { (_nowW - (_le select 1)) <= 15 }) then { _wep = _le select 0; };
        };
        if (_wep == "") then {
            _wep = [_inst] call MCO_CURATOR_ResolveUnitWeapon;
        };
    };
    if (_wep != "") then {
        _unit setVariable ["mco_curator_lastHitWep", [_wep, _inst, CBA_missionTime]];
    };
}] call CBA_fnc_addEventHandler;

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
    private _cData = createHashMapFromArray [
        ["gid", (group _unit) getVariable ["mco_curator_gid", -1]],
        ["state", _state],
        ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
    ];
    private _cUid = _unit getVariable ["mco_curator_uid", -1];
    if (_cUid >= 0) then { _cData set ["u_id", _cUid]; };
    ["ace_captive", _cData] call mco_curator_fnc_enqueueEvent;
}] call CBA_fnc_addEventHandler;

// 2b. Unified throttled player/AI gunfire + weapon/ammo attribution cache + special ordnance FX
["CAManBase", "FiredMan", {
    params ["_unit", "_weapon", "_muzzle", "", "_ammo", "_magazine", "_proj", "_veh"];
    if (!isServer || { isNull _unit }) exitWith {};
    private _nowF = CBA_missionTime;
    private _isThrowPut = _weapon in ["Throw", "Put"];
    private _lastFA = _unit getVariable ["mco_curator_lastFA", []];
    if (
        _isThrowPut
        || { _lastFA isEqualTo [] }
        || { (_lastFA select 0) != _weapon }
        || { (_lastFA select 1) != _ammo }
        || { (_nowF - (_lastFA select 2)) >= 2 }
    ) then {
        private _recWep = "";
        private _isExp = false;
        if (_isThrowPut) then {
            if (
                _ammo != ""
                && { !(_ammo isKindOf "SmokeShell") }
                && { !(_ammo isKindOf "Chemlight_base") }
                && { !(_ammo isKindOf "IRStrobeBase") }
                && { !(_ammo isKindOf "FlareCore") }
            ) then {
                if (_magazine != "") then {
                    [_magazine, "CfgMagazines"] call MCO_CURATOR_NoteClassName;
                    _recWep = _magazine;
                } else {
                    _recWep = _ammo;
                };
                _isExp = true;
            };
        } else {
            if (!isNull _veh) then {
                if ([_weapon] call MCO_CURATOR_IsLethalWeapon) then {
                    [typeOf _veh, "CfgVehicles"] call MCO_CURATOR_NoteClassName;
                    [_weapon, "CfgWeapons"] call MCO_CURATOR_NoteClassName;
                    _recWep = format ["%1 (%2)", typeOf _veh, _weapon];
                };
            } else {
                if ([_weapon] call MCO_CURATOR_IsLethalWeapon) then {
                    [_weapon, "CfgWeapons"] call MCO_CURATOR_NoteClassName;
                    _recWep = _weapon;
                };
            };
        };
        if (_recWep != "") then {
            private _fa = _unit getVariable ["mco_curator_firedAmmo", nil];
            if (isNil "_fa") then {
                _fa = createHashMap;
                _unit setVariable ["mco_curator_firedAmmo", _fa];
            };
            if (_ammo != "") then { _fa set [_ammo, [_recWep, _nowF]]; };
            if (_isExp) then { _unit setVariable ["mco_curator_lastExpWep", [_recWep, _nowF]]; };
            _unit setVariable ["mco_curator_lastLethalWep", [_recWep, _nowF]];
        };
        if (!_isThrowPut) then {
            _unit setVariable ["mco_curator_lastFA", [_weapon, _ammo, _nowF]];
        };
    };
    if (!_isThrowPut) then {
        [_unit, _weapon, _muzzle, _ammo, _veh, isPlayer _unit] call MCO_CURATOR_EmitShot;
    };
    [_unit, _ammo, _proj, _veh] call MCO_CURATOR_EmitOrdnance;
}] call CBA_fnc_addClassEventHandler;

// 2b2. Immediate player respawn & vehicle mount/dismount keyframes (eliminates 4s slice_a lag)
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
    [typeOf _veh, "CfgVehicles"] call MCO_CURATOR_NoteClassName;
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
    private _zSide = "";
    private _cls = "";
    private _wpType = "";
    private _pos = [0, 0, 0];

    if (_act in ["waypoint_placed", "waypoint_edited"]) then {
        if (_target isEqualType grpNull && {!isNull _target}) then {
            _target setVariable ["mco_curator_orderSeq", (_target getVariable ["mco_curator_orderSeq", 0]) + 1];
            _zSide = str (side _target);
            if ((side _target in [west, east, independent, civilian]) && { ({ isPlayer _x } count units _target) == 0 }) then {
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
            if (!isNull _g && { side _g in [west, east, independent, civilian] }) then {
                _zSide = str (side _g);
                if (({ isPlayer _x } count units _g) == 0) then {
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
            };
        } else {
            if (_extra isEqualType [] && {count _extra >= 2}) then {
                _cls = _extra param [0, ""];
                private _p = _extra param [1, [0, 0, 0]];
                _pos = [round (_p param [0, 0]), round (_p param [1, 0]), round (_p param [2, 0])];
                if (count _extra >= 3 && { (_extra select 2) isEqualType 0 }) then {
                    _gid = _extra select 2;
                };
                if (count _extra >= 4 && { (_extra select 3) isEqualType "" }) then {
                    _zSide = _extra select 3;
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
    if (_zSide != "") then { _evData set ["side", _zSide]; };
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
            ["mco_curator_zeus_ev", [missionNamespace getVariable ["ace_player", player], _c, "object_deleted", objNull, [typeOf _ent, getPosASL _ent, _dgid, str (side group _ent)]]] call CBA_fnc_serverEvent;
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
        private _me = player;
        if (!isNull _me && { alive _me }) then {
            private _tm = assignedTeam _me;
            if (_tm != "" && { _tm isNotEqualTo (_me getVariable ["mco_curator_tm", ""]) }) then {
                _me setVariable ["mco_curator_tm", _tm, true];
            };
        };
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
        MCO_CURATOR_SentClassNames = createHashMap;
        MCO_CURATOR_PendingClassNames = createHashMap;
        MCO_CURATOR_ShotThrottle = createHashMap;
        MCO_CURATOR_OrdThrottle = createHashMap;
        MCO_CURATOR_FastGids = createHashMap;
        MCO_CURATOR_LastGroupTdir = createHashMap;
        MCO_CURATOR_SliceMTick = 0;
        MCO_CURATOR_SliceMCursor = 0;
        MCO_CURATOR_FastPlayers = createHashMap;
        MCO_CURATOR_LastPlayerDir = createHashMap;
        MCO_CURATOR_LastSliceATime = -99;
        MCO_CURATOR_DirtyMarkers = createHashMap;
        MCO_CURATOR_TaskStates = createHashMap;
        MCO_CURATOR_ZeusThrottle = createHashMap;
        MCO_CURATOR_BlastSeq = 0;
        MCO_CURATOR_MortarPauseUntil = -1;
        [4, 25] call MCO_CURATOR_ScheduleStableScan;
    };

    // Slot priority 1: Poll incoming sidecar commands (up to 4 light cmds OR 1 heavy cmd per 0.25s tick)
    private _handledHeavy = false;
    if !(missionNamespace getVariable ["MCO_CURATOR_MOCK_CAPTURE", false]) then {
        for "_ci" from 1 to 4 do {
            private _poll = "mco_curator" callExtension ["poll", []];
            private _rc = _poll select 1;
            if (_rc == 0 && { (_poll select 0) != "" }) then {
                if ([_poll select 0] call mco_curator_fnc_handleCommand) then {
                    _handledHeavy = true;
                    break;
                };
            } else {
                if (_rc == 3) then {
                    diag_log format ["[MCO CURATOR] WARNING: truncated command dropped: %1", _poll select 0];
                } else {
                    if (_rc != 0) then { break; };
                };
            };
        };
    };
    if (_handledHeavy) exitWith {};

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

    // Lightweight 2s task state diff check (eliminates 30s slice_c task-transition lag)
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

    // Slot priority 3: Flush event ring-buffer, coalesced dirty markers & newly seen class names (at most every 1s)
    if ((count MCO_CURATOR_Events > 0 || { count MCO_CURATOR_DirtyMarkers > 0 } || { count MCO_CURATOR_PendingClassNames > 0 }) && { _now >= MCO_CURATOR_NextEventFlush }) exitWith {
        MCO_CURATOR_NextEventFlush = _now + 1;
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
        private _evCopy = [];
        if (count MCO_CURATOR_PendingClassNames > 0) then {
            private _cnCopy = createHashMap;
            {
                _cnCopy set [_x, _y];
                MCO_CURATOR_SentClassNames set [_x, _y];
            } forEach MCO_CURATOR_PendingClassNames;
            MCO_CURATOR_PendingClassNames = createHashMap;
            _evCopy pushBack (createHashMapFromArray [
                ["t", _now],
                ["e", "class_names"],
                ["d", _cnCopy]
            ]);
        };
        if (count MCO_CURATOR_Events > 0) then {
            _evCopy append MCO_CURATOR_Events;
            MCO_CURATOR_Events = [];
        };
        if !(_evCopy isEqualTo []) then {
            [createHashMapFromArray [
                ["k", "events"],
                ["t", _now],
                ["ev", _evCopy]
            ]] call mco_curator_fnc_sendPacket;
        };
    };

    // Slot priority 4: Schedule Slice A (players, every 4s)
    if (_now >= MCO_CURATOR_NextSliceA) exitWith {
        MCO_CURATOR_NextSliceA = _now + 4;
        call mco_curator_fnc_sliceA;
    };

    // Slot priority 5: Lightweight fast-mover / air pulse (every 2s when air/moving vehicles exist)
    if (_now >= MCO_CURATOR_NextSliceM) exitWith {
        MCO_CURATOR_NextSliceM = _now + 2;
        call MCO_CURATOR_EmitFastMovers;
    };

    // Slot priority 6: Continue active Slice B 5-group sweep
    if (count MCO_CURATOR_ActiveSliceB > 0) exitWith {
        private _chunk = MCO_CURATOR_ActiveSliceB select [0, 5];
        MCO_CURATOR_ActiveSliceB deleteRange [0, (count _chunk) min 5];
        private _isFinal = (count MCO_CURATOR_ActiveSliceB == 0);
        [_chunk, MCO_CURATOR_ActiveSweepId, _isFinal] call mco_curator_fnc_sliceB;
    };

    // Slot priority 7: Start Slice B sweep (every 15s, includes non-player BLUFOR)
    if (_now >= MCO_CURATOR_NextSliceB) exitWith {
        MCO_CURATOR_NextSliceB = _now + 15;
        MCO_CURATOR_SweepId = MCO_CURATOR_SweepId + 1;
        MCO_CURATOR_ActiveSweepId = MCO_CURATOR_SweepId;
        MCO_CURATOR_ActiveSliceB = allGroups select {
            !([_x] call MCO_CURATOR_IsSkipGroup)
            && { (count units _x > 0) || { ((_x getVariable ["mco_curator_gid", -1]) >= 0) && { !(_x getVariable ["mco_curator_deadSent", false]) } } }
        };
    };

    // Slot priority 8: Schedule Slice C (every 30s)
    if (_now >= MCO_CURATOR_NextSliceC) exitWith {
        MCO_CURATOR_NextSliceC = _now + 30;
        call mco_curator_fnc_sliceC;
    };
}, 0.25, []] call CBA_fnc_addPerFrameHandler;

diag_log "[MCO CURATOR] Initialized server telemetry & single-slot frame budgeter.";
