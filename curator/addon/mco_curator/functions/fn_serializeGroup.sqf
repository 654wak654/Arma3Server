params ["_grp", ["_isInitial", false], ["_west", []], ["_includePercep", false]];
if (!isServer || { isNull _grp }) exitWith { nil };

private _sd = side _grp;
if !(_sd in [west, east, independent, civilian]) exitWith { nil };
if (!isNil "MCO_CURATOR_IsSkipGroup" && { [_grp] call MCO_CURATOR_IsSkipGroup }) exitWith { nil };

private _alive = (units _grp) select { alive _x };
private _gid = [_grp, _isInitial] call mco_curator_fnc_assignGid;
if (_gid < 0) exitWith { nil };

if (_alive isEqualTo []) exitWith {
    if (_isInitial || { _grp getVariable ["mco_curator_deadSent", false] }) exitWith { nil };
    _grp setVariable ["mco_curator_deadSent", true];
    if (!isNil "MCO_CURATOR_LastGroupTdir") then { MCO_CURATOR_LastGroupTdir deleteAt _gid; };
    createHashMapFromArray [
        ["gid", _gid],
        ["sd", str _sd],
        ["n", 0]
    ]
};

if (_grp getVariable ["mco_curator_deadSent", false]) then {
    _grp setVariable ["mco_curator_deadSent", false];
};

private _ldr = leader _grp;
private _uncon = { _x getVariable ["ACE_isUnconscious", false] } count _alive;
private _cap = { _x getVariable ["ace_captives_isHandcuffed", false] } count _alive;

private _v = vehicle _ldr;
private _swIdx = _alive findIf { (vehicle _x) isKindOf "StaticWeapon" };
if (_swIdx >= 0) then {
    private _swVeh = vehicle (_alive select _swIdx);
    private _allStatic = ({ (vehicle _x) isKindOf "StaticWeapon" } count _alive) == count _alive;
    if (_allStatic || { ((vehicle _ldr) isKindOf "StaticWeapon") } || { count _alive <= 2 && { _ldr distance2D _swVeh < 25 } }) then {
        _v = _swVeh;
    };
};
private _inVeh = _v isNotEqualTo _ldr;

private _isGarrison =
    (_grp getVariable ["lambs_main_currentTactic", ""] == "taskGarrison")
    || { count (_ldr getVariable ["lambs_wp_eventhandlers", []]) > 0 };
private _isHoldFire =
    (combatMode _grp) == "BLUE"
    || { (behaviour _ldr) == "CARELESS" }
    || { !(_ldr checkAIFeature "TARGET") }
    || { !(_ldr checkAIFeature "AUTOCOMBAT") };
private _locked = if (_sd == west) then {
    true
} else {
    if (_sd == civilian) then {
        (_grp getVariable ["mco_curator_locked", false])
        || { _cap == count _alive }
        || { ({ captive _x } count _alive) == count _alive }
        || { !_inVeh && { !(_ldr checkAIFeature "PATH") || { !(_ldr checkAIFeature "MOVE") } } }
    } else {
        (_grp getVariable ["mco_curator_locked", false])
        || { _grp getVariable ["lambs_danger_disableGroupAI", false] }
        || { !(_ldr checkAIFeature "PATH") && { !_isGarrison } }
        || { _isHoldFire }
        || { _cap == count _alive }
    }
};
// Lock purpose (zero bytes on unlocked groups via MCO_CURATOR_SliceBDefaults): Python classifies core vs satellite pins
private _lkr = "";
if (_locked && { _sd != west }) then {
    private _rosterRow = ((missionNamespace getVariable ["MCO_CURATOR_Meta", createHashMap]) getOrDefault ["roster", createHashMap]) getOrDefault [str _gid, []];
    private _startCnt = (_rosterRow param [0, count _alive]) max (count _alive);
    _lkr = call {
        if (_grp getVariable ["mco_curator_locked", false]) exitWith { "explicit" };
        if (_cap == count _alive || { ({ captive _x } count _alive) == count _alive }) exitWith { "captive" };
        if (_isHoldFire) exitWith { "sleeper" };
        if ((_alive findIf { _x getVariable ["mco_is_hvt", false] }) >= 0) exitWith { "hvt" };
        if ((_alive findIf { _x getVariable ["mco_is_triggerman", false] }) >= 0) exitWith { "triggerman" };
        if (_grp getVariable ["mco_is_bldg_garrison", false]) exitWith { "garrison" };
        if (!_inVeh && { (_alive findIf { ((getPosATL _x) select 2) >= 3.5 }) >= 0 }) exitWith { "overwatch" };
        if (
            isNil { _grp getVariable "mco_is_bldg_garrison" }
            && { _startCnt <= 2 }
            && { !_inVeh }
            && { (binocular _ldr) != "" }
        ) exitWith { "spotter" };
        "pinned"
    };
};
private _vehCls = if (_inVeh) then { typeOf _v } else { "" };
if (_vehCls != "" && { !isNil "MCO_CURATOR_NoteClassName" }) then { [_vehCls, "CfgVehicles"] call MCO_CURATOR_NoteClassName; };
private _vehKind = if (!_inVeh) then { "" } else {
    if (_v isKindOf "StaticMortar") then { "STATIC_MORTAR" } else {
        if (_v isKindOf "StaticAAWeapon") then { "STATIC_AA" } else {
            if (_v isKindOf "StaticWeapon") then { "STATIC_MG" } else {
                if (_v isKindOf "Air") then { "AIR_SENSOR" } else {
                    if ((_v isKindOf "Tank") || { _v isKindOf "Wheeled_APC_F" }) then { "ARMORED_LR" } else { "TRANSPORT" }
                }
            }
        }
    }
};

private _isCargoOnly =
    _inVeh
    && { !(_v isKindOf "StaticWeapon") }
    && {
        ({
            (_x isEqualTo (driver _v))
            || { _x isEqualTo (gunner _v) }
            || { _x isEqualTo (commander _v) }
            || { _x isEqualTo (effectiveCommander _v) }
        } count _alive) == 0
    };
private _hasOtherCargo =
    _inVeh
    && { !(_v isKindOf "StaticWeapon") }
    && { ((crew _v) findIf { alive _x && { (group _x) isNotEqualTo _grp } }) >= 0 };
private _qrfTransit = _grp getVariable ["mco_curator_qrf_transit", false];
if (!_isInitial && { _qrfTransit }) then {
    private _qrfAge = CBA_missionTime - (_grp getVariable ["mco_curator_qrf_since", CBA_missionTime]);
    private _dismounted = !_inVeh;
    private _groundArrived =
        (!(_v isKindOf "Air"))
        && { !_isCargoOnly }
        && { !_hasOtherCargo || { _qrfAge > 180 } }
        && {
            (behaviour _ldr == "COMBAT")
            || { (_qrfAge > 45) && { ((currentWaypoint _grp) >= count (waypoints _grp)) || { count (waypoints _grp) <= 1 } } && { abs (speed _v) <= 3 } }
        };
    if (_dismounted || { _groundArrived }) then {
        _grp setVariable ["mco_curator_qrf_transit", false];
        _qrfTransit = false;
    };
};
if (_isCargoOnly) then { _qrfTransit = true; };

private _eff = _alive select {
    !(_x getVariable ["ACE_isUnconscious", false])
    && { !(_x getVariable ["ace_captives_isHandcuffed", false]) }
};
private _hasLrPack = false;
private _hasSrRadio = false;
{
    if (!_hasLrPack && { [_x] call MCO_CURATOR_HasLrPack }) then { _hasLrPack = true; };
    if (!_hasSrRadio && { [_x] call MCO_CURATOR_HasSrRadio }) then { _hasSrRadio = true; };
    if (_hasLrPack && _hasSrRadio) exitWith {};
} forEach _eff;

private _hasVehRadio = _inVeh && { !isNil "TFAR_fnc_hasVehicleRadio" } && { _v call TFAR_fnc_hasVehicleRadio };
private _hasNvg = ({ (hmd _x) != "" } count _eff) > 0;
private _hasAt = ({ (secondaryWeapon _x) != "" } count _eff) > 0;
private _vehMob = if (_inVeh) then { canMove _v } else { true };
private _vehGun = if (_inVeh) then { canFire _v } else { true };
private _mortarAmmo = -1;
private _mortarTypes = [];
if (_inVeh && { _v isKindOf "StaticMortar" }) then {
    _mortarAmmo = 0;
    { _mortarAmmo = _mortarAmmo + (_x select 1); } forEach (magazinesAmmo _v);
    private _mags = (getArtilleryAmmo [_v]) apply { toLowerANSI _x };
    if ((_mags findIf { (_x find "he" >= 0) || { _x find "shell" >= 0 } }) >= 0) then { _mortarTypes pushBack "he"; };
    if ((_mags findIf { _x find "smoke" >= 0 }) >= 0) then { _mortarTypes pushBack "smoke"; };
    if ((_mags findIf { (_x find "illum" >= 0) || { _x find "flare" >= 0 } }) >= 0) then { _mortarTypes pushBack "illum"; };
    if (_mortarTypes isEqualTo [] && { !(_mags isEqualTo []) }) then { _mortarTypes pushBack "he"; };
};

private _fac = faction _ldr;
private _coefNs = missionNamespace getVariable ["mco_factionCoefNamespace", objNull];
private _fCoef = if (!isNull _coefNs && { _fac != "" }) then { _coefNs getVariable [_fac, -1] } else { -1 };

private _unitsArr = [_alive, _ldr] call MCO_CURATOR_SerializeUnits;

private _motObj = if (_inVeh) then { _v } else { _ldr };
private _pos = getPosASL _motObj;
private _vel = velocity _motObj;
private _vx = round ((_vel select 0) * 10) / 10;
private _vy = round ((_vel select 1) * 10) / 10;
private _ldrDir = if (_inVeh) then { round (getDir _v) } else { [eyeDirection _ldr, getDir _ldr] call MCO_CURATOR_VecDir };
private _tDir = if (_inVeh) then { [_v] call MCO_CURATOR_TurretDir } else { -1 };
if (!isNil "MCO_CURATOR_LastGroupTdir") then {
    if (_tDir >= 0) then {
        MCO_CURATOR_LastGroupTdir set [_gid, _tDir];
    } else {
        MCO_CURATOR_LastGroupTdir deleteAt _gid;
    };
};

private _row = createHashMapFromArray [
    ["gid", _gid],
    ["sd", str _sd],
    ["fac", _fac],
    ["fcoef", _fCoef],
    ["n", count _alive],
    ["eff", count _eff],
    ["uc", _uncon],
    ["cap", _cap],
    ["p", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]],
    ["dir", _ldrDir],
    ["u", _unitsArr],
    ["b", behaviour _ldr],
    ["lk", _locked],
    ["lkr", _lkr],
    ["lt", _grp getVariable ["lambs_main_currentTactic", ""]],
    ["ut", _ldr getVariable ["lambs_main_currentTask", ""]],
    ["vc", _vehCls],
    ["vk", _vehKind],
    ["lrp", _hasLrPack],
    ["srr", _hasSrRadio],
    ["vr", _hasVehRadio],
    ["nvg", _hasNvg],
    ["at", _hasAt],
    ["vmob", _vehMob],
    ["vgun", _vehGun],
    ["ma", _mortarAmmo],
    ["mt", _mortarTypes],
    ["ldr", typeOf _ldr],
    ["rnk", rank _ldr],
    ["wp", count (waypoints _grp)],
    ["qt", _qrfTransit],
    ["orig", _grp getVariable ["mco_curator_origin", "mission"]],
    ["mr", _grp getVariable ["mco_curator_role", ""]]
];
if (_inVeh) then { _row set ["vid", netId _v]; };
if (abs _vx >= 0.2 || { abs _vy >= 0.2 }) then { _row set ["v", [_vx, _vy]]; };
if (_tDir >= 0) then { _row set ["tdir", _tDir]; };

private _enemySides = if (!isNil "MCO_CURATOR_EnemySides") then { call MCO_CURATOR_EnemySides } else { [east, independent] };
if (_includePercep && { _sd in _enemySides }) then {
    private _percep = [];
    private _seenVehs = [];
    {
        private _pv = vehicle _x;
        private _kaU = _grp knowsAbout _x;
        private _kaV = if (_pv isNotEqualTo _x) then { _grp knowsAbout _pv } else { 0 };
        private _ka = _kaU max _kaV;
        if (_ka >= 0.5) then {
            private _useVeh = false;
            private _tk = [];
            if (_kaV >= 0.5 && { _kaU < 0.5 }) then {
                if (_pv in _seenVehs) then { continue };
                _seenVehs pushBack _pv;
                _useVeh = true;
                _tk = _ldr targetKnowledge _pv;
            } else {
                _tk = _ldr targetKnowledge _x;
                if (_kaV >= 0.5) then {
                    private _tkV = _ldr targetKnowledge _pv;
                    if ((_tkV select 2) > (_tk select 2) || { (_tkV select 2) == (_tk select 2) && { _kaV > _kaU } }) then {
                        _useVeh = true;
                        _tk = _tkV;
                    };
                };
            };
            private _tp = _tk select 6;
            private _tSeen = _tk select 2;
            private _pErr = _tk select 5;
            private _seenAge = if (_tSeen > 0) then { round ((time - _tSeen) * 10) / 10 } else { -1 };
            private _pVeh = if (_pv isNotEqualTo _x && { _pErr < 20 } && { _ka >= 2.2 || { _useVeh && { _ka >= 1.5 } } }) then { typeOf _pv } else { "" };
            _percep pushBack [
                name _x,
                round (_ka * 100) / 100,
                _tk select 0,
                round (_tSeen * 10) / 10,
                round (_pErr * 10) / 10,
                [round (_tp select 0), round (_tp select 1), round (_tp select 2)],
                _seenAge,
                _pVeh
            ];
        };
    } forEach _west;
    _row set ["k", _percep];
};

if (!isNil "MCO_CURATOR_StripDefaults") then {
    [_row, MCO_CURATOR_SliceBDefaults] call MCO_CURATOR_StripDefaults;
};

_row
