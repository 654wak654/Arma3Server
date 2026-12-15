params ["_grp", ["_isInitial", false]];
if (!isServer || {isNull _grp} || {!(side _grp in [east, independent, civilian])} || {({ isPlayer _x } count units _grp) > 0}) exitWith { -1 };

private _gid = _grp getVariable ["mco_curator_gid", -1];
private _meta = missionNamespace getVariable ["MCO_CURATOR_Meta", createHashMap];
private _roster = _meta getOrDefault ["roster", createHashMap];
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
    if (!_isInitial && { !isNull _ldr } && { (side _grp) in [east, independent] } && { (vehicle _ldr) isNotEqualTo _ldr }) then {
        _grp setVariable ["mco_curator_qrf_transit", true];
        _grp setVariable ["mco_curator_qrf_since", CBA_missionTime];
    };
    _roster set [str _gid, [
        count _alive,
        [round (_pos select 0), round (_pos select 1), round (_pos select 2)],
        CBA_missionTime,
        _fac,
        str (side _grp),
        !_isInitial
    ]];
    _meta set ["roster", _roster];
    MCO_CURATOR_Meta = _meta;

    // Physical inventory radio roll for LOW-tier guerrillas (strip by default; scarce SL radio, higher when isolated)
    if (
        (side _grp) in [east, independent]
        && { !isNull _ldr }
        && { !(_grp getVariable ["mco_curator_radioRolled", false]) }
    ) then {
        _grp setVariable ["mco_curator_radioRolled", true];
        private _coefNs = missionNamespace getVariable ["mco_factionCoefNamespace", objNull];
        private _fCoef = if (!isNull _coefNs && { _fac != "" }) then { _coefNs getVariable [_fac, 1.0] } else { 1.0 };
        if (_fCoef < 0.95) then {
            private _hasExplicitHardware = ({
                (_x getVariable ["lambs_danger_dangerRadio", false])
                || { "b_radiobag_01_" in (toLowerANSI (backpack _x)) }
                || { getNumber (configFile >> "CfgVehicles" >> backpack _x >> "tf_hasLRradio") == 1 }
                || { (vehicle _x isNotEqualTo _x) && { !isNil "TFAR_fnc_hasVehicleRadio" } && { (vehicle _x) call TFAR_fnc_hasVehicleRadio } }
            } count _alive) > 0;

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
};

// Attach throttled acoustic FiredMan EH once per living AI unit (never players — handled by CAManBase class EH)
{
    if (alive _x && {!isPlayer _x} && {!(_x getVariable ["mco_curator_firedEh", false])}) then {
        _x setVariable ["mco_curator_firedEh", true];
        _x addEventHandler ["FiredMan", {
            params ["_unit", "_weapon", "_muzzle", "", "_ammo", "", "", "_veh"];
            if (isPlayer _unit || {_weapon in ["Throw", "Put"]}) exitWith {};
            private _g = group _unit;
            private _gid = _g getVariable ["mco_curator_gid", -1];
            private _key = format ["g_%1", _gid];
            private _lastMap = missionNamespace getVariable ["MCO_CURATOR_ShotThrottle", createHashMap];
            private _lastT = _lastMap getOrDefault [_key, -99];
            if ((CBA_missionTime - _lastT) < 5) exitWith {};
            _lastMap set [_key, CBA_missionTime];

            private _inVeh = !isNull _veh;
            private _m0 = if (!_inVeh && { _muzzle == _weapon }) then { (_unit weaponAccessories _weapon) param [0, ""] } else { "" };
            private _sup = false;
            if (_m0 != "") then {
                private _ii = configFile >> "CfgWeapons" >> _m0 >> "ItemInfo";
                _sup = (getNumber (_ii >> "soundTypeIndex") == 1) || { isNumber (_ii >> "AmmoCoef" >> "audibleFire") && { getNumber (_ii >> "AmmoCoef" >> "audibleFire") < 0.7 } };
            };
            private _pos = getPosASL _unit;
            private _isHeavy = _inVeh || { _weapon == secondaryWeapon _unit } || { _ammo isKindOf "RocketCore" } || { _ammo isKindOf "MissileCore" } || { _ammo isKindOf "ShellCore" };
            ["shot", createHashMapFromArray [
                ["gid", _gid],
                ["side", str (side _g)],
                ["player", false],
                ["sup", _sup],
                ["heavy", _isHeavy],
                ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
            ]] call mco_curator_fnc_enqueueEvent;
        }];
    };
} forEach (units _grp);

_gid
