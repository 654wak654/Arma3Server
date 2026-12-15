params ["_grp", ["_isInitial", false]];
if (!isServer || {isNull _grp}) exitWith { -1 };

private _gid = _grp getVariable ["mco_curator_gid", -1];
private _meta = missionNamespace getVariable ["MCO_CURATOR_Meta", createHashMap];
if (_gid < 0) then {
    _gid = (_meta getOrDefault ["nextGid", 1]);
    _meta set ["nextGid", _gid + 1];
    _grp setVariable ["mco_curator_gid", _gid];

    private _alive = (units _grp) select { alive _x };
    private _ldr = leader _grp;
    private _pos = if (!isNull _ldr) then { getPosASL _ldr } else { [0, 0, 0] };
    private _fac = if (!isNull _ldr) then { faction _ldr } else { "" };
    if (!_isInitial && { !isNull _ldr } && { (side _grp) in [east, independent] } && { (vehicle _ldr) isNotEqualTo _ldr }) then {
        _grp setVariable ["mco_curator_qrf_transit", true];
    };
    private _roster = _meta getOrDefault ["roster", createHashMap];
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
};

// Attach throttled acoustic FiredMan EH once per living unit (max 1 event per group per 5s)
{
    if (alive _x && {!(_x getVariable ["mco_curator_firedEh", false])}) then {
        _x setVariable ["mco_curator_firedEh", true];
        _x addEventHandler ["FiredMan", {
            params ["_unit", "_weapon", "", "", "_ammo", "", "_projectile"];
            if (_weapon in ["Throw", "Put"]) exitWith {};
            private _g = group _unit;
            private _gid = _g getVariable ["mco_curator_gid", -1];
            private _isP = isPlayer _unit;
            private _key = if (_isP) then { "west_fire" } else { format ["g_%1", _gid] };
            private _lastMap = missionNamespace getVariable ["MCO_CURATOR_ShotThrottle", createHashMap];
            private _lastT = _lastMap getOrDefault [_key, -99];
            if ((CBA_missionTime - _lastT) < 5) exitWith {};
            _lastMap set [_key, CBA_missionTime];

            private _sup = ((_unit weaponAccessories _weapon) param [0, ""]) != "";
            private _pos = getPosASL _unit;
            private _isHeavy = (_weapon == secondaryWeapon _unit) || { _ammo isKindOf "RocketCore" } || { _ammo isKindOf "MissileCore" } || { _ammo isKindOf "ShellCore" };
            ["shot", createHashMapFromArray [
                ["gid", _gid],
                ["side", str (side _g)],
                ["player", _isP],
                ["sup", _sup],
                ["heavy", _isHeavy],
                ["pos", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]]
            ]] call mco_curator_fnc_enqueueEvent;
        }];
    };
} forEach (units _grp);

_gid
