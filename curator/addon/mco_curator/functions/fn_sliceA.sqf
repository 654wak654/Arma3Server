if (!isServer) exitWith {};

private _players = (call BIS_fnc_listPlayers) select { !isNull _x };
private _specUnits = if (!isNil "ace_spectator_fnc_players") then { call ace_spectator_fnc_players } else { [] };
private _arr = [];
{
    private _u = _x;
    private _ow = _u getVariable ["ace_medical_openWounds", createHashMap];
    private _owCnt = 0;
    if (_ow isEqualType createHashMap) then {
        { _owCnt = _owCnt + count _y; } forEach _ow;
    };
    private _frac = _u getVariable ["ace_medical_fractures", [0, 0, 0, 0, 0, 0]];
    private _hasFrac = (_frac isEqualType []) && { (_frac findIf { _x > 0 }) >= 0 };
    private _v = vehicle _u;
    private _inVeh = _v isNotEqualTo _u;
    if (_inVeh && { !isNil "MCO_CURATOR_NoteClassName" }) then { [typeOf _v, "CfgVehicles"] call MCO_CURATOR_NoteClassName; };
    private _vDmg = if (_inVeh) then { round ((damage _v) * 100) / 100 } else { 0 };
    private _vFuel = if (_inVeh) then { round ((fuel _v) * 100) / 100 } else { 0 };
    private _motObj = if (_inVeh) then { _v } else { _u };
    private _pos = getPosASL _motObj;
    private _vel = velocity _motObj;
    private _vx = round ((_vel select 0) * 10) / 10;
    private _vy = round ((_vel select 1) * 10) / 10;
    private _uDir = if (_inVeh) then { round (getDir _v) } else { [eyeDirection _u, getDir _u] call MCO_CURATOR_VecDir };
    private _tDir = if (_inVeh) then { [_v] call MCO_CURATOR_TurretDir } else { -1 };
    private _pUid = getPlayerUID _u;
    private _isAlive = alive _u;
    private _isUncon = _u getVariable ["ACE_isUnconscious", false];
    private _isSpec = _u in _specUnits;
    if (_isAlive && { !_isSpec }) then {
        if (!isNil "MCO_CURATOR_LastPlayerDir") then { MCO_CURATOR_LastPlayerDir set [_pUid, _uDir]; };
        if (!isNil "MCO_CURATOR_FastPlayers") then {
            private _isFast = if (_inVeh) then {
                (_v isKindOf "Air") || { abs (speed _v) > 3 }
            } else {
                (!_isUncon) && { (abs _vx >= 0.35) || { abs _vy >= 0.35 } }
            };
            if (_isFast) then {
                MCO_CURATOR_FastPlayers set [_pUid, true];
            } else {
                MCO_CURATOR_FastPlayers deleteAt _pUid;
            };
        };
    } else {
        if (!isNil "MCO_CURATOR_FastPlayers") then { MCO_CURATOR_FastPlayers deleteAt _pUid; };
    };

    private _tm = _u getVariable ["mco_curator_tm", ""];
    if (_tm == "") then { _tm = assignedTeam _u; };
    if (_tm == "") then { _tm = "MAIN"; };

    private _pRow = createHashMapFromArray [
        ["uid", _pUid],
        ["n", name _u],
        ["grp", groupId (group _u)],
        ["tm", _tm],
        ["p", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]],
        ["dir", _uDir],
        ["a", _isAlive],
        ["u", _isUncon],
        ["ca", _u getVariable ["ace_medical_inCardiacArrest", false]],
        ["bv", round ((_u getVariable ["ace_medical_bloodVolume", 6.0]) * 100) / 100],
        ["bl", round ((_u getVariable ["ace_medical_woundBleeding", 0]) * 1000) / 1000],
        ["ow", _owCnt],
        ["fr", _hasFrac],
        ["lm", _u getVariable ["ace_medical_isLimping", false]],
        ["pn", round ((_u getVariable ["ace_medical_pain", 0]) * 100) / 100],
        ["md", _u getVariable ["ace_medical_medicClass", 0]],
        ["sp", round ((getSuppression _u) * 100) / 100],
        ["vh", if (_inVeh) then { typeOf _v } else { "" }],
        ["vid", if (_inVeh) then { netId _v } else { "" }],
        ["vd", _vDmg],
        ["vf", _vFuel],
        ["spc", _isSpec]
    ];
    if (abs _vx >= 0.2 || { abs _vy >= 0.2 }) then { _pRow set ["v", [_vx, _vy]]; };
    if (_tDir >= 0) then { _pRow set ["tdir", _tDir]; };
    if (!isNil "MCO_CURATOR_StripDefaults") then {
        [_pRow, MCO_CURATOR_SliceADefaults] call MCO_CURATOR_StripDefaults;
    };
    _arr pushBack _pRow;
} forEach _players;

private _specs = _specUnits apply { name _x };

private _fobs = [];
{
    private _obj = _x param [0, objNull];
    private _lbl = _x param [1, ""];
    if (!isNull _obj && {alive _obj}) then {
        private _fp = getPosASL _obj;
        _fobs pushBack [round (_fp select 0), round (_fp select 1), _lbl];
    };
} forEach (missionNamespace getVariable ["mco_fobs", []]);

private _rps = [];
private _rpMap = missionNamespace getVariable ["mco_rallyPoints", createHashMap];
if (_rpMap isEqualType createHashMap) then {
    {
        private _dish = _y param [0, objNull];
        if (!isNull _dish && {alive _dish}) then {
            private _rp = getPosASL _dish;
            _rps pushBack [_x, round (_rp select 0), round (_rp select 1)];
        };
    } forEach _rpMap;
};

MCO_CURATOR_LastSliceATime = CBA_missionTime;
private _pkt = createHashMapFromArray [
    ["k", "slice_a"],
    ["t", CBA_missionTime],
    ["p", _arr],
    ["spec", _specs],
    ["spec_t", missionNamespace getVariable ["mco_spectatorTime", 240]],
    ["fobs", _fobs],
    ["rps", _rps]
];
[_pkt] call mco_curator_fnc_sendPacket;
