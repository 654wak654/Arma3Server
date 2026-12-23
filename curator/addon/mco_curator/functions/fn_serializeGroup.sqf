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
private _pos = getPosASL _ldr;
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
        || { _cap == count _alive }
    }
};
private _vehCls = if (_inVeh) then { typeOf _v } else { "" };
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

private _qrfTransit = _grp getVariable ["mco_curator_qrf_transit", false];
if (!_isInitial && { _qrfTransit }) then {
    private _qrfAge = CBA_missionTime - (_grp getVariable ["mco_curator_qrf_since", CBA_missionTime]);
    private _dismounted = !_inVeh;
    private _groundArrived = (!(_v isKindOf "Air")) && { (behaviour _ldr == "COMBAT") || { (_qrfAge > 45) && { count (waypoints _grp) <= 1 } && { abs (speed _v) <= 3 } } };
    if (_dismounted || { _groundArrived }) then {
        _grp setVariable ["mco_curator_qrf_transit", false];
        _qrfTransit = false;
    };
};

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
if (_inVeh && { _v isKindOf "StaticMortar" }) then {
    _mortarAmmo = 0;
    { _mortarAmmo = _mortarAmmo + (_x select 1); } forEach (magazinesAmmo _v);
};

private _fac = faction _ldr;
private _coefNs = missionNamespace getVariable ["mco_factionCoefNamespace", objNull];
private _fCoef = if (!isNull _coefNs && { _fac != "" }) then { _coefNs getVariable [_fac, -1] } else { -1 };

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
                    private _pw = toLowerANSI (primaryWeapon _eu);
                    if ("lmg" in _pw || { "mmg" in _pw } || { "m249" in _pw } || { "m240" in _pw } || { "pkm" in _pw } || { "pkp" in _pw } || { "rpk" in _pw } || { "mg3" in _pw }) then {
                        _eRole = "G";
                    };
                };
            };
        };
    };
    private _eUid = [_eu] call MCO_CURATOR_AssignUid;
    _unitsArr pushBack [round (_ep select 0), round (_ep select 1), _eDir, _eSt, _eRole, _eUid];
};

private _motObj = if (_inVeh) then { _v } else { _ldr };
private _vel = velocity _motObj;
private _vx = round ((_vel select 0) * 10) / 10;
private _vy = round ((_vel select 1) * 10) / 10;
private _ldrDir = if (_inVeh) then { round (getDir _v) } else { [eyeDirection _ldr, getDir _ldr] call MCO_CURATOR_VecDir };
private _tDir = if (_inVeh) then { [_v] call MCO_CURATOR_TurretDir } else { -1 };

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
    ["ldr", typeOf _ldr],
    ["rnk", rank _ldr],
    ["wp", count (waypoints _grp)],
    ["qt", _qrfTransit],
    ["orig", _grp getVariable ["mco_curator_origin", "mission"]]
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

_row
