params ["_grp", ["_isInitial", false]];
if (!isServer || {isNull _grp} || {!(side _grp in [east, independent, civilian])} || {({ isPlayer _x } count units _grp) > 0}) exitWith { -1 };

private _gid = _grp getVariable ["mco_curator_gid", -1];
private _meta = missionNamespace getVariable ["MCO_CURATOR_Meta", createHashMap];
private _roster = _meta getOrDefault ["roster", createHashMap];
private _enemySides = if (!isNil "MCO_CURATOR_EnemySides") then { call MCO_CURATOR_EnemySides } else { [east, independent] };
private _isDyn = !_isInitial && { (CBA_missionTime - (_meta getOrDefault ["opStartTime", 0])) > 90 };
if (_gid < 0) then {
    _gid = missionNamespace getVariable ["MCO_CURATOR_NextGid", 1];
    MCO_CURATOR_NextGid = _gid + 1;
    _grp setVariable ["mco_curator_gid", _gid];
};

if !(str _gid in _roster) then {
    private _alive = (units _grp) select { alive _x };
    private _ldr = leader _grp;
    private _pos = if (!isNull _ldr) then { getPosASL _ldr } else { [0, 0, 0] };
    private _fac = if (!isNull _ldr) then { faction _ldr } else { "" };
    if (_isDyn && { !isNull _ldr } && { (side _grp) in _enemySides } && { (vehicle _ldr) isNotEqualTo _ldr }) then {
        _grp setVariable ["mco_curator_qrf_transit", true];
        _grp setVariable ["mco_curator_qrf_since", CBA_missionTime];
    };
    _roster set [str _gid, [
        count _alive,
        [round (_pos select 0), round (_pos select 1), round (_pos select 2)],
        CBA_missionTime,
        _fac,
        str (side _grp),
        _isDyn
    ]];
    _meta set ["roster", _roster];
    MCO_CURATOR_Meta = _meta;

    // Physical inventory radio roll for LOW-tier guerrillas (strip by default; scarce SL radio, higher when isolated)
    if (
        (side _grp) in _enemySides
        && { !isNull _ldr }
        && { !(_grp getVariable ["mco_curator_radioRolled", false]) }
    ) then {
        _grp setVariable ["mco_curator_radioRolled", true];
        private _coefNs = missionNamespace getVariable ["mco_factionCoefNamespace", objNull];
        private _fCoef = if (!isNull _coefNs && { _fac != "" }) then { _coefNs getVariable [_fac, 1.0] } else { 1.0 };
        if (_fCoef < 0.95) then {
            private _isMortarCrew = ({ (vehicle _x) isKindOf "StaticMortar" } count _alive) > 0;
            private _hasExplicitHardware = _isMortarCrew || {
                ({
                    ([_x] call MCO_CURATOR_HasLrPack)
                    || { (vehicle _x isNotEqualTo _x) && { !isNil "TFAR_fnc_hasVehicleRadio" } && { (vehicle _x) call TFAR_fnc_hasVehicleRadio } }
                } count _alive) > 0
            };

            if (_isMortarCrew) then {
                private _facL = toLowerANSI _fac;
                if (
                    !("ind_l_f" in _facL)
                    && { !("looter" in _facL) }
                    && { ({ ([_x] call MCO_CURATOR_HasLrPack) || { [_x] call MCO_CURATOR_HasSrRadio } } count _alive) == 0 }
                ) then {
                    private _radioCls = if (side _grp == east) then { "TFAR_fadak" } else { "TFAR_anprc148jem" };
                    if !(isClass (configFile >> "CfgWeapons" >> _radioCls)) then { _radioCls = "ItemRadio"; };
                    _ldr linkItem _radioCls;
                };
            };

            if (!_hasExplicitHardware) then {
                {
                    private _u = _x;
                    {
                        if (_x isKindOf ["ItemRadio", configFile >> "CfgWeapons"]) then {
                            _u unlinkItem _x;
                        };
                    } forEach (assignedItems _u);
                    {
                        if (_x isKindOf ["ItemRadio", configFile >> "CfgWeapons"]) then {
                            _u removeItem _x;
                        };
                    } forEach (items _u);
                } forEach _alive;

                private _facL = toLowerANSI _fac;
                if (!("ind_l_f" in _facL) && { !("looter" in _facL) }) then {
                    private _nearestDist = 99999;
                    {
                        if (_x isNotEqualTo _grp && { side _x == side _grp }) then {
                            private _ol = leader _x;
                            if (!isNull _ol && { alive _ol } && { faction _ol == _fac }) then {
                                private _d = _ldr distance2D _ol;
                                if (_d < _nearestDist) then { _nearestDist = _d; };
                            };
                        };
                    } forEach allGroups;

                    private _chance = if (_nearestDist > 900) then { 0.55 } else { if (_nearestDist > 400) then { 0.30 } else { 0.15 } };
                    private _ldrL = toLowerANSI (typeOf _ldr);
                    private _isLeaderRole =
                        ("_sl" in _ldrL) || { "_tl" in _ldrL } || { "officer" in _ldrL } || { "leader" in _ldrL } || { "warlord" in _ldrL }
                        || { (rank _ldr) in ["SERGEANT", "LIEUTENANT", "CAPTAIN", "MAJOR", "COLONEL"] };
                    if (_isLeaderRole) then { _chance = (_chance + 0.10) min 0.75; };

                    if (random 1 < _chance) then {
                        private _radioCls = if (side _grp == east) then { "TFAR_fadak" } else { "TFAR_anprc148jem" };
                        if !(isClass (configFile >> "CfgWeapons" >> _radioCls)) then { _radioCls = "ItemRadio"; };
                        _ldr linkItem _radioCls;
                    };
                };
            };
        };
    };
} else {
    private _row = _roster get (str _gid);
    if ((CBA_missionTime - (_row param [2, -999])) < 30) then {
        private _aliveCnt = { alive _x } count (units _grp);
        if (_aliveCnt > (_row param [0, 0])) then {
            _row set [0, _aliveCnt];
        };
    };
};

// Attach throttled acoustic FiredMan EH once per living AI unit (never players — handled by CAManBase class EH)
{
    if (alive _x && {!isPlayer _x} && {!(_x getVariable ["mco_curator_firedEh", false])}) then {
        _x setVariable ["mco_curator_firedEh", true];
        _x addEventHandler ["FiredMan", {
            params ["_unit", "_weapon", "_muzzle", "", "_ammo", "", "", "_veh"];
            if (isPlayer _unit) exitWith {};
            [_unit, _weapon, _muzzle, _ammo, _veh, false] call MCO_CURATOR_EmitShot;
        }];
    };
} forEach (units _grp);

_gid
