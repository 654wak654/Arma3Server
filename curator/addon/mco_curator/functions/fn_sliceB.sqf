params [["_grps", []], ["_sweepId", 0], ["_isFinal", false]];
if (!isServer) exitWith {};

private _west = (call BIS_fnc_listPlayers) select { alive _x && { side group _x == west } };
private _arr = [];

{
    private _grp = _x;
    if (isNull _grp) then { continue };
    private _sd = side _grp;
    if !(_sd in [east, independent, civilian]) then { continue };

    private _us = units _grp;
    private _alive = _us select { alive _x };
    private _gid = [_grp, false] call mco_curator_fnc_assignGid;
    if (_gid < 0) then { continue };
    if (_alive isEqualTo []) then {
        _arr pushBack (createHashMapFromArray [
            ["gid", _gid],
            ["sd", str _sd],
            ["n", 0]
        ]);
        continue;
    };

    private _ldr = leader _grp;
    private _pos = getPosASL _ldr;
    private _uncon = { _x getVariable ["ACE_isUnconscious", false] } count _alive;
    private _cap = { _x getVariable ["ace_captives_isHandcuffed", false] } count _alive;

    // Detect LOCKED / pinned / sleeper / static flags (distinguish LAMBS garrisons from mission-pinned sentries)
    private _isGarrison =
        (_grp getVariable ["lambs_main_currentTactic", ""] == "taskGarrison")
        || { count (_ldr getVariable ["lambs_wp_eventhandlers", []]) > 0 };
    private _locked =
        (_grp getVariable ["mco_curator_locked", false])
        || { _grp getVariable ["lambs_danger_disableGroupAI", false] }
        || { !(_ldr checkAIFeature "PATH") && { !_isGarrison } }
        || { _cap == count _alive };

    private _v = vehicle _ldr;
    private _inVeh = _v isNotEqualTo _ldr;
    private _vehCls = if (_inVeh) then { typeOf _v } else { "" };
    private _vehAlt = if (_inVeh) then { round ((getPosATL _v) select 2) } else { 0 };
    private _vehSpd = if (_inVeh) then { round (abs (speed _v)) } else { 0 };
    private _qrfTransit = _grp getVariable ["mco_curator_qrf_transit", false];
    if (_qrfTransit) then {
        private _qrfAge = CBA_missionTime - (_grp getVariable ["mco_curator_qrf_since", CBA_missionTime]);
        private _dismounted = !_inVeh;
        private _groundArrived = (!(_v isKindOf "Air")) && { (behaviour _ldr == "COMBAT") || { (_qrfAge > 45) && { count (waypoints _grp) <= 1 } && { _vehSpd <= 3 } } };
        if (_dismounted || { _groundArrived }) then {
            _grp setVariable ["mco_curator_qrf_transit", false];
            _qrfTransit = false;
        };
    };

    // Physical radio hardware check on conscious, uncuffed units (LR backpack / SR inventory / vehicle radio)
    private _eff = _alive select {
        !(_x getVariable ["ACE_isUnconscious", false])
        && { !(_x getVariable ["ace_captives_isHandcuffed", false]) }
    };
    private _hasLrPack = false;
    private _hasSrRadio = false;
    {
        if (
            !_hasLrPack
            && {
                (_x getVariable ["lambs_danger_dangerRadio", false])
                || { "b_radiobag_01_" in (toLowerANSI (backpack _x)) }
                || { getNumber (configFile >> "CfgVehicles" >> backpack _x >> "tf_hasLRradio") == 1 }
            }
        ) then {
            _hasLrPack = true;
        };
        if (
            !_hasSrRadio
            && { (((assignedItems _x) + (items _x)) findIf { _x isKindOf ["ItemRadio", configFile >> "CfgWeapons"] }) >= 0 }
        ) then {
            _hasSrRadio = true;
        };
        if (_hasLrPack && _hasSrRadio) exitWith {};
    } forEach _eff;

    private _hasVehRadio = _inVeh && { !isNil "TFAR_fnc_hasVehicleRadio" } && { _v call TFAR_fnc_hasVehicleRadio };

    // Engine perception of living WEST players (server-local authoritative!)
    private _percep = [];
    if (_sd in [east, independent]) then {
        {
            private _ka = _grp knowsAbout _x;
            if (_ka >= 0.5) then {
                private _tk = _ldr targetKnowledge _x;
                private _tp = _tk select 6;
                private _tSeen = _tk select 2;
                private _seenAge = if (_tSeen > 0) then { round ((time - _tSeen) * 10) / 10 } else { -1 };
                _percep pushBack [
                    name _x,
                    round (_ka * 100) / 100,
                    _tk select 0,
                    round (_tSeen * 10) / 10,
                    round ((_tk select 5) * 10) / 10,
                    [round (_tp select 0), round (_tp select 1), round (_tp select 2)],
                    _seenAge
                ];
            };
        } forEach _west;
    };

    private _ldrCls = typeOf _ldr;
    private _ldrRank = rank _ldr;
    private _fac = faction _ldr;
    private _coefNs = missionNamespace getVariable ["mco_factionCoefNamespace", objNull];
    private _fCoef = if (!isNull _coefNs && { _fac != "" }) then { _coefNs getVariable [_fac, 1.0] } else { 1.0 };

    _arr pushBack (createHashMapFromArray [
        ["gid", _gid],
        ["sd", str _sd],
        ["fac", _fac],
        ["fcoef", _fCoef],
        ["n", count _alive],
        ["uc", _uncon],
        ["cap", _cap],
        ["p", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]],
        ["b", behaviour _ldr],
        ["cm", combatMode _grp],
        ["lk", _locked],
        ["lt", _grp getVariable ["lambs_main_currentTactic", ""]],
        ["ut", _ldr getVariable ["lambs_main_currentTask", ""]],
        ["lc", round ((_grp getVariable ["lambs_danger_contact", 0]) * 10) / 10],
        ["vc", _vehCls],
        ["va", _vehAlt],
        ["vs", _vehSpd],
        ["lrp", _hasLrPack],
        ["srr", _hasSrRadio],
        ["vr", _hasVehRadio],
        ["ldr", _ldrCls],
        ["rnk", _ldrRank],
        ["wp", count (waypoints _grp)],
        ["qt", _qrfTransit],
        ["orig", _grp getVariable ["mco_curator_origin", "mission"]],
        ["k", _percep]
    ]);
} forEach _grps;

private _pkt = createHashMapFromArray [
    ["k", "slice_b"],
    ["t", CBA_missionTime],
    ["sw", _sweepId],
    ["fin", _isFinal],
    ["g", _arr]
];
[_pkt] call mco_curator_fnc_sendPacket;
