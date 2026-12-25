params ["_cmd"];
if (!isServer || {!(_cmd isEqualType createHashMap)}) exitWith {};

private _aid = _cmd getOrDefault ["action_id", ""];
private _kind = _cmd getOrDefault ["kind", ""];
private _snapId = _cmd getOrDefault ["snapshot_id", -1];
private _cmdTime = _cmd getOrDefault ["t", CBA_missionTime];

private _audit = {
    params ["_ok", "_reason"];
    [_aid, _snapId, _kind, _ok, _reason] call MCO_CURATOR_SendAudit;
};

if (_kind == "noop") exitWith {
    [true, "noop"] call _audit;
};

// 1. Snapshot staleness & server FPS gate
private _defaultMaxAge = missionNamespace getVariable ["MCO_CURATOR_MaxActionAge", 65];
private _maxAge = ((_cmd getOrDefault ["max_age", _defaultMaxAge]) max 10) min 150;
private _cmdAge = CBA_missionTime - _cmdTime;
if (_cmdAge < -5 || { _cmdAge > _maxAge }) exitWith {
    [false, format ["stale_snapshot:%1s", round _cmdAge]] call _audit;
};
if (diag_fps < 25) exitWith {
    [false, format ["low_fps:%1", round diag_fps]] call _audit;
};

// Shared helpers
private _findGrp = {
    params ["_gid"];
    if !(_gid isEqualType 0) exitWith { grpNull };
    if (_gid < 0) exitWith { grpNull };
    private _found = grpNull;
    {
        if ((_x getVariable ["mco_curator_gid", -1]) == _gid) exitWith { _found = _x; };
    } forEach allGroups;
    _found
};

private _enemySides = if (!isNil "MCO_CURATOR_EnemySides") then { call MCO_CURATOR_EnemySides } else { [east, independent] };

private _isProtected = {
    params ["_grp"];
    if (isNull _grp) exitWith { "group_null" };
    if !(side _grp in _enemySides) exitWith { "invalid_side" };
    if (!local _grp) exitWith { "group_not_local" };
    if (({ isPlayer _x } count units _grp) > 0) exitWith { "contains_players" };
    private _alive = (units _grp) select { alive _x };
    if (_alive isEqualTo []) exitWith { "group_dead" };
    if (({ !isNull (_x getVariable ["bis_fnc_moduleRemoteControl_owner", objNull]) } count _alive) > 0) exitWith { "zeus_remote_controlled" };
    if (_grp getVariable ["mco_curator_locked", false]) exitWith { "group_locked" };
    if (_grp getVariable ["lambs_danger_disableGroupAI", false]) exitWith { "lambs_disabled_locked" };
    private _ldr = leader _grp;
    if ((combatMode _grp) == "BLUE" || { (behaviour _ldr) == "CARELESS" } || { !(_ldr checkAIFeature "TARGET") } || { !(_ldr checkAIFeature "AUTOCOMBAT") }) exitWith {
        "sleeper_hold_fire"
    };
    private _isGarrison =
        (_grp getVariable ["lambs_main_currentTactic", ""] == "taskGarrison")
        || { count (_ldr getVariable ["lambs_wp_eventhandlers", []]) > 0 };
    if (!(_ldr checkAIFeature "PATH") && { !_isGarrison }) exitWith { "pinned_no_path" };
    if (({ (captive _x) || { _x getVariable ["ace_captives_isHandcuffed", false] } } count _alive) == count _alive) exitWith { "captives" };
    private _swIdx = _alive findIf { (vehicle _x) isKindOf "StaticWeapon" };
    private _isStaticCrew =
        ((vehicle _ldr) isKindOf "StaticWeapon")
        || { ({ (vehicle _x) isKindOf "StaticWeapon" } count _alive) == count _alive }
        || { _swIdx >= 0 && { count _alive <= 2 } && { _ldr distance2D (vehicle (_alive select _swIdx)) < 25 } };
    if (_isStaticCrew) exitWith { "static_crew" };
    private _v = vehicle _ldr;
    // Respect in-transit SCRIPTED_QRF (airborne heli, mounted convoy, or cargo-only passenger squad) until dismount/arrival
    if (_v isKindOf "Air") exitWith { "in_transit_air" };
    if (
        _v isNotEqualTo _ldr
        && { !(_v isKindOf "StaticWeapon") }
        && {
            ({
                (_x isEqualTo (driver _v))
                || { _x isEqualTo (gunner _v) }
                || { _x isEqualTo (commander _v) }
                || { _x isEqualTo (effectiveCommander _v) }
            } count _alive) == 0
        }
    ) exitWith {
        "in_transit_cargo"
    };
    if (_v isNotEqualTo _ldr && { _grp getVariable ["mco_curator_qrf_transit", false] }) exitWith { "in_transit_qrf" };
    ""
};

private _hasComms = {
    params ["_grp"];
    if (isNull _grp) exitWith { false };
    private _eff = (units _grp) select {
        alive _x
        && { !(_x getVariable ["ACE_isUnconscious", false]) }
        && { !(_x getVariable ["ace_captives_isHandcuffed", false]) }
    };
    if (_eff isEqualTo []) exitWith { false };
    // Match Python can_receive_order: own SR/LR/vehicle radio required (local shout is outbound only)
    ({
        ([_x] call MCO_CURATOR_HasLrPack)
        || { [_x] call MCO_CURATOR_HasSrRadio }
        || { (vehicle _x isNotEqualTo _x) && { !isNil "TFAR_fnc_hasVehicleRadio" } && { (vehicle _x) call TFAR_fnc_hasVehicleRadio } }
    } count _eff) > 0
};

private _canReceiveIntel = {
    params ["_grp"];
    if (isNull _grp) exitWith { "group_null" };
    if !(side _grp in _enemySides) exitWith { "invalid_side" };
    if (!local _grp) exitWith { "group_not_local" };
    if (({ isPlayer _x } count units _grp) > 0) exitWith { "contains_players" };
    private _alive = (units _grp) select { alive _x };
    if (_alive isEqualTo []) exitWith { "group_dead" };
    if (({ !isNull (_x getVariable ["bis_fnc_moduleRemoteControl_owner", objNull]) } count _alive) > 0) exitWith { "zeus_remote_controlled" };
    if (_grp getVariable ["mco_curator_locked", false]) exitWith { "group_locked" };
    if (({ (captive _x) || { _x getVariable ["ace_captives_isHandcuffed", false] } } count _alive) == count _alive) exitWith { "captives" };
    ""
};

private _unstickGrp = {
    params ["_grp", ["_stance", "AUTO"]];
    _grp enableAttack true;
    _grp setVariable ["lambs_main_currentTactic", ""];
    {
        if (
            alive _x
            && { !isPlayer _x }
            && { !(_x getVariable ["ACE_isUnconscious", false]) }
            && { lifeState _x isNotEqualTo "INCAPACITATED" }
            && { !(captive _x) }
            && { !(_x getVariable ["ace_captives_isHandcuffed", false]) }
            && { !(_x getVariable ["ace_captives_isSurrendering", false]) }
            && { isNull (_x getVariable ["bis_fnc_moduleRemoteControl_owner", objNull]) }
        ) then {
            if (vehicle _x isEqualTo _x) then {
                if (!isNil "MCO_OP_UnstickUnit") then {
                    [_x, _stance] call MCO_OP_UnstickUnit;
                } else {
                    [_x, ""] remoteExec ["switchMove", 0];
                    _x setUnitPos _stance;
                    _x forceSpeed -1;
                };
            };
            _x enableAI "TARGET";
            _x enableAI "AUTOTARGET";
            _x enableAI "WEAPONAIM";
            _x enableAI "FIREWEAPON";
        };
    } forEach (units _grp);
};

private _wakeGrp = {
    params ["_grp"];
    if (!isNull _grp && { dynamicSimulationEnabled _grp }) then {
        _grp enableDynamicSimulation false;
        {
            if (alive _x && { !simulationEnabled _x }) then {
                _x enableSimulationGlobal true;
            };
        } forEach (units _grp);
    };
};

private _regEntities = {
    params ["_objs", ["_grps", []]];
    if (!isNil "MCO_OP_Objects") then { MCO_OP_Objects append _objs; };
    if (!isNil "MCO_OP_Groups") then { MCO_OP_Groups append _grps; };
    { _x addCuratorEditableObjects [_objs, true]; } forEach allCurators;
};

private _toPos3 = {
    params ["_p"];
    if !(_p isEqualType [] && { count _p >= 2 }) exitWith { [] };
    [_p select 0, _p select 1, 0]
};

private _bumpOrderSeq = {
    params ["_grp"];
    private _seq = (_grp getVariable ["mco_curator_orderSeq", 0]) + 1;
    _grp setVariable ["mco_curator_orderSeq", _seq];
    _seq
};

private _isLandVeh = {
    params ["_grp"];
    private _l = leader _grp;
    private _v = vehicle _l;
    !isNull _l && { _v isNotEqualTo _l } && { !(_v isKindOf "StaticWeapon") } && { !(_v isKindOf "Air") } && { !(_v isKindOf "Ship") }
};

private _snapRoad = {
    params ["_p", ["_rad", 250]];
    if (_p isEqualTo []) exitWith { [] };
    private _rds = (_p nearRoads _rad) select { count (roadsConnectedTo _x) > 0 };
    if (_rds isEqualTo []) then { _rds = _p nearRoads (_rad * 2); };
    if (_rds isEqualTo []) exitWith { [_p select 0, _p select 1, 0] };
    private _best = _rds select 0;
    private _bestD = _best distance2D _p;
    {
        private _d = _x distance2D _p;
        if (_d < _bestD) then { _best = _x; _bestD = _d; };
    } forEach _rds;
    private _rp = getPosATL _best;
    [_rp select 0, _rp select 1, 0]
};

private _addRoadPatrol = {
    params ["_grp", "_ctr", "_rad", "_snapFn"];
    private _pts = [];
    private _baseAng = random 360;
    private _scanR = (_rad max 180) min 600;
    for "_i" from 0 to 3 do {
        private _cand = _ctr getPos [_rad * 0.75, (_baseAng + (_i * 90)) mod 360];
        private _rp = [_cand, _scanR] call _snapFn;
        if (!((_rp nearRoads 25) isEqualTo []) && { (_pts findIf { _x distance2D _rp < 50 }) == -1 }) then {
            _pts pushBack _rp;
        };
    };
    if (count _pts >= 2) then {
        {
            private _w = _grp addWaypoint [_x, 0];
            _w setWaypointType "MOVE";
            _w setWaypointBehaviour "AWARE";
            _w setWaypointSpeed "LIMITED";
            _w setWaypointCompletionRadius 25;
        } forEach _pts;
        private _wc = _grp addWaypoint [_pts select 0, 0];
        _wc setWaypointType "CYCLE";
        _wc setWaypointBehaviour "AWARE";
        _wc setWaypointSpeed "LIMITED";
    } else {
        private _holdPos = [_ctr, _scanR] call _snapFn;
        private _wh = _grp addWaypoint [_holdPos, 0];
        _wh setWaypointType "HOLD";
        _wh setWaypointBehaviour "AWARE";
    };
};

// === Dispatch closed 10-action palette ===
switch (_kind) do {

    // 1. relay_radio_intel (earned-knowledge reveal only for targets sender genuinely knows)
    case "relay_radio_intel": {
        private _fg = [_cmd getOrDefault ["from_group", -1]] call _findGrp;
        private _tg = [_cmd getOrDefault ["to_group", -1]] call _findGrp;
        private _sg = [_cmd getOrDefault ["source_gid", -1]] call _findGrp;
        if (isNull _sg || { !(side _sg in _enemySides) }) then { _sg = _fg; };
        private _pos = [_cmd getOrDefault ["pos", []]] call _toPos3;
        private _intelKind = toLowerANSI (_cmd getOrDefault ["intel_kind", "contact"]);
        if (isNull _fg || { isNull _tg }) exitWith { [false, "relay_group_missing"] call _audit; };
        if (({ alive _x } count units _fg) == 0 || { ({ alive _x } count units _tg) == 0 }) exitWith { [false, "relay_group_dead"] call _audit; };
        if !(side _fg in _enemySides) exitWith { [false, "relay_sender_bad_side"] call _audit; };
        private _tgProt = [_tg] call _canReceiveIntel;
        if (_tgProt != "") exitWith { [false, format ["relay_target_%1", _tgProt]] call _audit; };
        private _tgLdr = leader _tg;
        if (
            (combatMode _tg) == "BLUE"
            || { (behaviour _tgLdr) == "CARELESS" }
            || { !(_tgLdr checkAIFeature "TARGET") }
            || { !(_tgLdr checkAIFeature "AUTOCOMBAT") }
            || { ((units _tg) findIf { alive _x && { _x getVariable ["mco_is_triggerman", false] } }) >= 0 }
        ) exitWith {
            [false, "relay_target_sleeper_or_triggerman"] call _audit;
        };

        private _delay = ((_cmd getOrDefault ["delay_s", 6]) max 3) min 15;
        private _tier = _cmd getOrDefault ["tier", "NORM"];
        private _revealVal = switch (_tier) do {
            case "LOW": { 1.6 };
            case "HIGH": { 2.6 };
            case "SUPER": { 3.2 };
            default { 2.0 };
        };

        [{
            params ["_fg", "_tg", "_sg", "_pos", "_revealVal", "_intelKind", "_aid", "_snapId", "_wakeGrp"];
            if (isNull _fg || { isNull _tg }) exitWith {};
            private _fAlive = (units _fg) select { alive _x && { !(_x getVariable ["ACE_isUnconscious", false]) } && { !(_x getVariable ["ace_captives_isHandcuffed", false]) } };
            private _tAlive = (units _tg) select { alive _x && { !(_x getVariable ["ACE_isUnconscious", false]) } && { !(_x getVariable ["ace_captives_isHandcuffed", false]) } };
            if (_fAlive isEqualTo [] || { _tAlive isEqualTo [] }) exitWith {
                [_aid, _snapId, "relay_radio_intel", false, "relay_sender_killed_during_delay"] call MCO_CURATOR_SendAudit;
            };
            // Verify sender still has radio hardware or is within live LAMBS shout range at expiry
            private _lambsShare = (missionNamespace getVariable ["lambs_main_combatShareRange", 60]) min (missionNamespace getVariable ["lambs_main_radioShout", 60]);
            private _shoutMax = if (missionNamespace getVariable ["lambs_main_radioDisabled", false]) then { 0 } else { _lambsShare max 0 };
            private _closeShout = _shoutMax > 0 && { ((leader _fg) distance2D (leader _tg)) <= _shoutMax };
            private _senderHasRadio = _closeShout || {
                ({
                    ([_x] call MCO_CURATOR_HasLrPack)
                    || { [_x] call MCO_CURATOR_HasSrRadio }
                    || { (vehicle _x isNotEqualTo _x) && { !isNil "TFAR_fnc_hasVehicleRadio" } && { (vehicle _x) call TFAR_fnc_hasVehicleRadio } }
                } count _fAlive) > 0
            };
            if (!_senderHasRadio) exitWith {
                [_aid, _snapId, "relay_radio_intel", false, "relay_rto_killed_during_delay"] call MCO_CURATOR_SendAudit;
            };

            [_tg] call _wakeGrp;
            private _tLdr = leader _tg;
            private _tv = vehicle _tLdr;
            private _inVeh = _tv isNotEqualTo _tLdr;
            if (behaviour _tLdr isNotEqualTo "CARELESS") then {
                if (_intelKind == "contact") then {
                    _tg setBehaviour "COMBAT";
                } else {
                    if (behaviour _tLdr isNotEqualTo "COMBAT") then {
                        _tg setBehaviour "AWARE";
                    };
                };
            };
            // Only reveal real players (or their occupied vehicles) that the intel source or rebroadcaster genuinely knows about
            if (_intelKind == "contact" && { _pos isNotEqualTo [] }) then {
                private _targets = [];
                {
                    private _pv = vehicle _x;
                    private _kaU = (if (!isNull _sg) then { _sg knowsAbout _x } else { 0 }) max (_fg knowsAbout _x);
                    private _kaV = if (_pv isNotEqualTo _x) then {
                        (if (!isNull _sg) then { _sg knowsAbout _pv } else { 0 }) max (_fg knowsAbout _pv)
                    } else {
                        0
                    };
                    private _tgt = if (_kaV > _kaU) then { _pv } else { _x };
                    if ((_kaU max _kaV) >= 1.0 && { (_tgt distance2D _pos) <= 450 }) then {
                        _targets pushBackUnique _tgt;
                    };
                } forEach ((call BIS_fnc_listPlayers) select { alive _x && { side group _x == west } });
                if !(_targets isEqualTo []) then {
                    private _effRev = if (_inVeh) then { _revealVal max 2.2 } else { _revealVal };
                    { _tg reveal [_x, _effRev]; } forEach (_targets select [0, 3]);
                };
            };
            if (_pos isNotEqualTo []) then {
                private _watchAgl = [_pos select 0, _pos select 1, 1.5];
                if (_inVeh) then {
                    private _gnr = gunner _tv;
                    private _cmdr = commander _tv;
                    if (!isNull _gnr && { alive _gnr }) then { _gnr doWatch _watchAgl; };
                    if (!isNull _cmdr && { alive _cmdr }) then { _cmdr doWatch _watchAgl; };
                    _tLdr doWatch _watchAgl;
                } else {
                    private _tEye = eyePos _tLdr;
                    private _tDir = vectorNormalized [(_pos select 0) - (_tEye select 0), (_pos select 1) - (_tEye select 1), 0];
                    if ((_tLdr distance2D _pos) > 3 && { !(lineIntersects [_tEye, _tEye vectorAdd (_tDir vectorMultiply 5), _tLdr]) }) then {
                        _tLdr doWatch _watchAgl;
                    };
                };
            };
        }, [_fg, _tg, _sg, _pos, _revealVal, _intelKind, _aid, _snapId, _wakeGrp], _delay] call CBA_fnc_waitAndExecute;

        [true, format ["relay_scheduled:%1s", round _delay]] call _audit;
    };

    // 2. dispatch_investigate (respects mode: scout_pair | cautious_probe)
    case "dispatch_investigate": {
        private _grp = [_cmd getOrDefault ["group_id", -1]] call _findGrp;
        private _pos = [_cmd getOrDefault ["pos", []]] call _toPos3;
        private _mode = toLowerANSI (_cmd getOrDefault ["mode", "cautious_probe"]);
        if (_pos isEqualTo []) exitWith { [false, "bad_pos"] call _audit; };
        private _prot = [_grp] call _isProtected;
        if (_prot != "") exitWith { [false, _prot] call _audit; };
        if !([_grp] call _hasComms) exitWith { [false, "order_no_comms"] call _audit; };
        if (behaviour (leader _grp) == "COMBAT") exitWith { [false, "already_in_combat"] call _audit; };
        private _ldrVeh = vehicle (leader _grp);
        if (_ldrVeh isNotEqualTo (leader _grp) && { !(canMove _ldrVeh) }) exitWith {
            [false, "vehicle_immobilized"] call _audit;
        };

        [_grp] call _wakeGrp;
        private _ldr = leader _grp;
        private _onFoot = (vehicle _ldr) isEqualTo _ldr;
        private _splitDone = false;

        if (_mode == "scout_pair" && { _onFoot }) then {
            private _eff = (units _grp) select {
                alive _x
                && { !isPlayer _x }
                && { (vehicle _x) isEqualTo _x }
                && { !(_x getVariable ["ACE_isUnconscious", false]) }
                && { lifeState _x isNotEqualTo "INCAPACITATED" }
                && { !(captive _x) }
                && { !(_x getVariable ["ace_captives_isHandcuffed", false]) }
                && { isNull (_x getVariable ["bis_fnc_moduleRemoteControl_owner", objNull]) }
            };
            if (count _eff >= 4) then {
                // Detach 2 non-leader, non-LR-RTO scouts so the parent squad keeps its leader/comms & post
                private _pool = _eff select { _x isNotEqualTo _ldr };
                private _nonRto = _pool select { !([_x] call MCO_CURATOR_HasLrPack) };
                private _picks = if (count _nonRto >= 2) then { _nonRto select [0, 2] } else { _pool select [0, 2] };
                private _scoutGrp = createGroup [side _grp, true];
                _scoutGrp setVariable ["mco_curator_origin", "scout_split"];
                _scoutGrp setVariable ["mco_curator_radioRolled", true];
                _picks joinSilent _scoutGrp;
                {
                    if (!isNil "lambs_main_fnc_removeEventhandlers") then {
                        [_x, _x getVariable ["lambs_wp_eventhandlers", []]] call lambs_main_fnc_removeEventhandlers;
                    };
                    _x setVariable ["lambs_wp_eventhandlers", nil];
                    _x enableAI "PATH";
                } forEach _picks;
                // Parent squad already passed _hasComms; ensure the detached recon pair carries a handheld SR radio to report back
                if (({ ([_x] call MCO_CURATOR_HasLrPack) || { [_x] call MCO_CURATOR_HasSrRadio } } count _picks) == 0) then {
                    [leader _scoutGrp, _scoutGrp] call MCO_CURATOR_GiveSrRadio;
                };
                private _scoutGid = [_scoutGrp, false] call mco_curator_fnc_assignGid;
                if (!isNil "MCO_OP_Groups") then { MCO_OP_Groups pushBack _scoutGrp; };
                { _x addCuratorEditableObjects [_picks, false]; } forEach allCurators;
                [_scoutGrp, "AUTO"] call _unstickGrp;
                _scoutGrp setBehaviourStrong "AWARE";
                _scoutGrp setSpeedMode "LIMITED";
                _scoutGrp setCombatMode "YELLOW";
                _scoutGrp setFormation "DIAMOND";

                private _wp1 = _scoutGrp addWaypoint [_pos, 30];
                _wp1 setWaypointType "MOVE";
                _wp1 setWaypointBehaviour "AWARE";
                _wp1 setWaypointSpeed "LIMITED";
                _wp1 setWaypointCompletionRadius 40;

                private _wp2 = _scoutGrp addWaypoint [_pos, 35];
                _wp2 setWaypointType "SAD";
                _wp2 setWaypointBehaviour "STEALTH";
                _wp2 setWaypointSpeed "LIMITED";

                [true, format ["investigate_scout_pair:G%1", _scoutGid]] call _audit;
                _splitDone = true;
            };
        };
        if (_splitDone) exitWith {};

        [_grp] call _bumpOrderSeq;
        [_grp] call CBA_fnc_clearWaypoints;
        _grp = [_grp, true, true] call lambs_wp_fnc_taskReset;
        [_grp, "AUTO"] call _unstickGrp;
        { _x doWatch objNull; } forEach (units _grp);
        _grp setBehaviourStrong "AWARE";
        _grp setSpeedMode "LIMITED";
        _grp setCombatMode "YELLOW";
        _grp setFormation (if (_mode == "scout_pair") then { "DIAMOND" } else { "WEDGE" });

        private _landVeh = [_grp] call _isLandVeh;
        private _wpPos = if (_landVeh) then { [_pos, 250] call _snapRoad } else { _pos };
        private _wp1 = _grp addWaypoint [_wpPos, if (_landVeh) then { 0 } else { 35 }];
        _wp1 setWaypointType "MOVE";
        _wp1 setWaypointBehaviour "AWARE";
        _wp1 setWaypointSpeed "LIMITED";
        _wp1 setWaypointCompletionRadius (if (_landVeh) then { 25 } else { 45 });

        private _wp2 = _grp addWaypoint [_wpPos, if (_landVeh) then { 0 } else { 40 }];
        _wp2 setWaypointType "SAD";
        _wp2 setWaypointBehaviour (if (!_landVeh && { _mode == "scout_pair" }) then { "STEALTH" } else { "AWARE" });
        _wp2 setWaypointSpeed "LIMITED";

        [true, format ["investigate_%1", if (_mode == "scout_pair") then { "scout_probe" } else { "cautious_probe" }]] call _audit;
    };

    // 3. task_maneuver_group
    case "task_maneuver_group": {
        private _grp = [_cmd getOrDefault ["group_id", -1]] call _findGrp;
        private _pos = [_cmd getOrDefault ["pos", []]] call _toPos3;
        private _order = _cmd getOrDefault ["order", "patrol_shift"];
        private _rad = ((_cmd getOrDefault ["radius", 160]) max 60) min 500;
        if (_pos isEqualTo []) exitWith { [false, "bad_pos"] call _audit; };
        private _prot = [_grp] call _isProtected;
        if (_prot != "") exitWith { [false, _prot] call _audit; };
        if !([_grp] call _hasComms) exitWith { [false, "order_no_comms"] call _audit; };
        private _ldrVeh = vehicle (leader _grp);
        if (_ldrVeh isNotEqualTo (leader _grp) && { !(canMove _ldrVeh) }) exitWith {
            [false, "vehicle_immobilized"] call _audit;
        };
        if (_order in ["cqb_clear", "defend_garrison"] && { _ldrVeh isNotEqualTo (leader _grp) }) exitWith {
            [false, "order_invalid_for_vehicle"] call _audit;
        };

        [_grp] call _wakeGrp;
        private _orderSeq = [_grp] call _bumpOrderSeq;
        [_grp] call CBA_fnc_clearWaypoints;
        _grp = [_grp, true, true] call lambs_wp_fnc_taskReset;
        [_grp, "AUTO"] call _unstickGrp;
        { _x doWatch objNull; } forEach (units _grp);
        _grp setBehaviourStrong "AWARE";

        private _landVeh = [_grp] call _isLandVeh;
        private _orderOk = true;
        switch (_order) do {
            case "patrol_shift": {
                if (_landVeh) then {
                    [_grp, _pos, _rad, _snapRoad] call _addRoadPatrol;
                    _grp setBehaviour "AWARE";
                    _grp setSpeedMode "LIMITED";
                } else {
                    [_grp, _pos, _rad, 4, [], true] call lambs_wp_fnc_taskPatrol;
                    _grp setBehaviour "AWARE";
                    _grp setSpeedMode "LIMITED";
                    { _x setWaypointBehaviour "AWARE"; _x setWaypointSpeed "LIMITED"; } forEach (waypoints _grp);
                };
            };
            case "creep_flank": {
                // Non-homing flank onto the reported noisy position (no player-homing taskCreep!)
                private _ldrPos = getPosATL (leader _grp);
                private _dir = _ldrPos getDir _pos;
                private _sideDir = _dir + (selectRandom [-90, 90]);
                private _flankPt = _pos getPos [((_rad * 0.45) max 50) min 120, _sideDir];
                if (surfaceIsWater _flankPt) then { _flankPt = _pos; };
                private _fPos = if (_landVeh) then { [_flankPt, 250] call _snapRoad } else { _flankPt };
                private _tPos = if (_landVeh) then { [_pos, 250] call _snapRoad } else { _pos };
                private _wpF = _grp addWaypoint [_fPos, if (_landVeh) then { 0 } else { 20 }];
                _wpF setWaypointType "MOVE";
                _wpF setWaypointBehaviour "AWARE";
                _wpF setWaypointSpeed "NORMAL";
                _wpF setWaypointCompletionRadius (if (_landVeh) then { 25 } else { 35 });
                private _wpS = _grp addWaypoint [_tPos, if (_landVeh) then { 0 } else { 30 }];
                _wpS setWaypointType "SAD";
                _wpS setWaypointBehaviour (if (_landVeh) then { "AWARE" } else { "STEALTH" });
                _wpS setWaypointSpeed "LIMITED";
            };
            case "hunt_area": {
                // Non-homing move + local area search around reported noisy position (no player-homing taskHunt!)
                private _hPos = if (_landVeh) then { [_pos, 250] call _snapRoad } else { _pos };
                private _wpM = _grp addWaypoint [_hPos, if (_landVeh) then { 0 } else { 30 }];
                _wpM setWaypointType "MOVE";
                _wpM setWaypointBehaviour "AWARE";
                _wpM setWaypointSpeed "NORMAL";
                _wpM setWaypointCompletionRadius (if (_landVeh) then { 25 } else { 45 });
                private _wpS = _grp addWaypoint [_hPos, if (_landVeh) then { 0 } else { (_rad min 180) max 60 }];
                _wpS setWaypointType "SAD";
                _wpS setWaypointBehaviour "AWARE";
                _wpS setWaypointSpeed "LIMITED";
            };
            case "cqb_clear": {
                private _cqbRad = _rad min 150;
                private _hasBld = ((nearestObjects [_pos, ["House", "Building"], _cqbRad]) findIf {
                    damage _x < 0.7 && { count (_x buildingPos -1) >= 1 }
                }) >= 0;
                if (!_hasBld) then {
                    private _wpM = _grp addWaypoint [_pos, 30];
                    _wpM setWaypointType "MOVE";
                    _wpM setWaypointBehaviour "AWARE";
                    _wpM setWaypointSpeed "NORMAL";
                    _wpM setWaypointCompletionRadius 40;
                    private _wpS = _grp addWaypoint [_pos, (_rad min 150) max 60];
                    _wpS setWaypointType "SAD";
                    _wpS setWaypointBehaviour "AWARE";
                    _wpS setWaypointSpeed "LIMITED";
                } else {
                    if (((leader _grp) distance2D _pos) <= _cqbRad) then {
                        [_grp, _pos, _cqbRad, 21] spawn lambs_wp_fnc_taskCQB;
                    } else {
                        private _wpM = _grp addWaypoint [_pos, 25];
                        _wpM setWaypointType "MOVE";
                        _wpM setWaypointBehaviour "AWARE";
                        _wpM setWaypointSpeed "NORMAL";
                        _wpM setWaypointCompletionRadius 45;
                        [
                            {
                                params ["_g", "_dest", "_cRad", "_seq"];
                                isNull _g
                                || { (_g getVariable ["mco_curator_orderSeq", 0]) != _seq }
                                || { ({ alive _x } count units _g) == 0 }
                                || { ((leader _g) distance2D _dest) <= _cRad }
                            },
                            {
                                params ["_g", "_dest", "_cRad", "_seq"];
                                if (isNull _g || { (_g getVariable ["mco_curator_orderSeq", 0]) != _seq }) exitWith {};
                                if (({ alive _x } count units _g) == 0) exitWith {};
                                if (_g getVariable ["mco_curator_locked", false]) exitWith {};
                                [_g] call CBA_fnc_clearWaypoints;
                                [_g, _dest, _cRad, 21] spawn lambs_wp_fnc_taskCQB;
                            },
                            [_grp, _pos, _cqbRad, _orderSeq],
                            240,
                            {}
                        ] call CBA_fnc_waitUntilAndExecute;
                    };
                };
            };
            case "assault_pos": {
                if ((vehicle (leader _grp)) isEqualTo (leader _grp)) then {
                    [_grp, _pos, false, 20] spawn lambs_wp_fnc_taskAssault;
                } else {
                    private _aPos = if (_landVeh) then { [_pos, 250] call _snapRoad } else { _pos };
                    _grp setBehaviourStrong "AWARE";
                    _grp setCombatMode "RED";
                    _grp setSpeedMode "FULL";
                    private _wpA = _grp addWaypoint [_aPos, if (_landVeh) then { 0 } else { 20 }];
                    _wpA setWaypointType "MOVE";
                    _wpA setWaypointBehaviour "AWARE";
                    _wpA setWaypointCombatMode "RED";
                    _wpA setWaypointSpeed "FULL";
                    _wpA setWaypointCompletionRadius (if (_landVeh) then { 25 } else { 35 });
                    private _wpS = _grp addWaypoint [_aPos, if (_landVeh) then { 0 } else { 35 }];
                    _wpS setWaypointType "SAD";
                    _wpS setWaypointBehaviour "COMBAT";
                    _wpS setWaypointCombatMode "RED";
                    _wpS setWaypointSpeed "NORMAL";
                };
            };
            case "defend_garrison": {
                [_grp, _pos, _rad min 120, [], false, false, -1, false] call lambs_wp_fnc_taskGarrison;
                _grp setBehaviour "AWARE";
            };
            default {
                _orderOk = false;
                [false, format ["unknown_order:%1", _order]] call _audit;
            };
        };

        if (_orderOk) then {
            [true, format ["maneuver:%1", _order]] call _audit;
        };
    };

    // 4. tactical_withdraw (smoke screen + LAMBS retreat / garrison fallback)
    case "tactical_withdraw": {
        private _grp = [_cmd getOrDefault ["group_id", -1]] call _findGrp;
        private _pos = [_cmd getOrDefault ["pos", []]] call _toPos3;
        private _popSmoke = _cmd getOrDefault ["pop_smoke", true];
        if (_pos isEqualTo []) exitWith { [false, "bad_pos"] call _audit; };
        private _prot = [_grp] call _isProtected;
        if (_prot != "") exitWith { [false, _prot] call _audit; };
        if !([_grp] call _hasComms) exitWith { [false, "order_no_comms"] call _audit; };

        [_grp] call _wakeGrp;
        private _ldr = leader _grp;
        if (_popSmoke) then {
            // Pop 1 smoke canister ~12m opposite fallback direction
            private _awayDir = (_ldr getDir _pos) + 180;
            private _smokePos = _ldr getPos [12, _awayDir];
            private _smk = createVehicle ["SmokeShell", _smokePos, [], 0, "CAN_COLLIDE"];
            _smk setVelocity [sin _awayDir * 3, cos _awayDir * 3, 2];
            private _sGid = _grp getVariable ["mco_curator_gid", -1];
            private _sPosAsl = getPosASL _smk;
            private _sMeta = createHashMapFromArray [
                ["k", "smoke"],
                ["col", "white"],
                ["cls", "SmokeShell"],
                ["side", str (side _grp)],
                ["player", false],
                ["by", if (_sGid >= 0) then { format ["G%1", _sGid] } else { str (side _grp) }],
                ["dir", round _awayDir],
                ["pos", [round (_sPosAsl select 0), round (_sPosAsl select 1), round (_sPosAsl select 2)]]
            ];
            if (_sGid >= 0) then { _sMeta set ["gid", _sGid]; };
            [_smk, _sMeta, 4] call MCO_CURATOR_BindDelayedOrd;
        };

        private _orderSeq = [_grp] call _bumpOrderSeq;
        [_grp] call CBA_fnc_clearWaypoints;
        _grp = [_grp, true, true] call lambs_wp_fnc_taskReset;
        [_grp, "AUTO"] call _unstickGrp;
        { _x doWatch objNull; } forEach (units _grp);
        private _v = vehicle (leader _grp);
        private _onFoot = (_v isEqualTo (leader _grp));

        // Consolidate after withdrawal: garrison nearby buildings on foot, road-HOLD for land vehicles, or GUARD on foot
        private _consolidate = {
            params ["_g", "_dest", "_seq", "_unstickFn", "_snapFn"];
            if (isNull _g || { (_g getVariable ["mco_curator_orderSeq", 0]) != _seq }) exitWith {};
            if (({ alive _x } count units _g) == 0) exitWith {};
            if (_g getVariable ["mco_curator_locked", false]) exitWith {};
            [_g, "AUTO"] call _unstickFn;
            _g setCombatMode "YELLOW";
            _g setSpeedMode "LIMITED";
            private _l = leader _g;
            private _v = vehicle _l;
            private _foot = _v isEqualTo _l;
            private _landV = !_foot && { !(_v isKindOf "Air") } && { !(_v isKindOf "Ship") };
            private _hasBld = _foot && {
                ((nearestObjects [_dest, ["House", "Building"], 90]) findIf {
                    damage _x < 0.7 && { count (_x buildingPos -1) >= 2 }
                }) >= 0
            };
            if (_hasBld) then {
                [_g, _dest, 90, [], false, false, -1, false] call lambs_wp_fnc_taskGarrison;
                _g setBehaviour "AWARE";
            } else {
                _g setBehaviour "AWARE";
                _g setCombatMode "YELLOW";
                _g setSpeedMode "LIMITED";
                private _cPos = if (_landV) then { [_dest, 250] call _snapFn } else { _dest };
                private _wp = _g addWaypoint [_cPos, if (_landV) then { 0 } else { 25 }];
                _wp setWaypointType (if (_landV) then { "HOLD" } else { "GUARD" });
                _wp setWaypointBehaviour "AWARE";
            };
        };

        // Drain any lingering LAMBS taskAssault per-unit PFH before garrisoning so doAssaultUnitReset cannot wipe garrison EHs
        private _onArrive = {
            params ["_g", "_dest", "_seq", "_unstickFn", "_consolidateFn", "_snapFn"];
            if (isNull _g || { (_g getVariable ["mco_curator_orderSeq", 0]) != _seq }) exitWith {};
            if (({ alive _x } count units _g) == 0) exitWith {};
            if (_g getVariable ["mco_curator_locked", false]) exitWith {};
            _g = [_g, true, true] call lambs_wp_fnc_taskReset;
            private _stillAssault = ({ alive _x && { _x getVariable ["lambs_wp_taskAssault", false] } } count units _g) > 0;
            if (_stillAssault) then {
                private _finish = {
                    params ["_g2", "_d2", "_s2", "_u2", "_c2", "_sn2"];
                    [_g2, _d2, _s2, _u2, _sn2] call _c2;
                };
                [
                    {
                        params ["_g2", "", "_s2"];
                        isNull _g2
                        || { (_g2 getVariable ["mco_curator_orderSeq", 0]) != _s2 }
                        || { ({ alive _x && { _x getVariable ["lambs_wp_taskAssault", false] } } count units _g2) == 0 }
                    },
                    _finish,
                    [_g, _dest, _seq, _unstickFn, _consolidateFn, _snapFn],
                    5,
                    _finish
                ] call CBA_fnc_waitUntilAndExecute;
            } else {
                [_g, _dest, _seq, _unstickFn, _snapFn] call _consolidateFn;
            };
        };

        if (!_onFoot && { canMove _v }) then {
            private _wLand = !(_v isKindOf "Air") && { !(_v isKindOf "Ship") };
            private _wPos = if (_wLand) then { [_pos, 250] call _snapRoad } else { _pos };
            _grp setBehaviourStrong "AWARE";
            _grp setCombatMode "GREEN";
            _grp enableAttack false;
            _grp setSpeedMode "FULL";
            private _wpW = _grp addWaypoint [_wPos, if (_wLand) then { 0 } else { 25 }];
            _wpW setWaypointType "MOVE";
            _wpW setWaypointBehaviour "AWARE";
            _wpW setWaypointCombatMode "GREEN";
            _wpW setWaypointSpeed "FULL";
            _wpW setWaypointCompletionRadius (if (_wLand) then { 25 } else { 45 });
            [
                {
                    params ["_g", "_dest", "_seq"];
                    isNull _g
                    || { (_g getVariable ["mco_curator_orderSeq", 0]) != _seq }
                    || { ({ alive _x } count units _g) == 0 }
                    || { ((leader _g) distance2D _dest) <= 65 }
                },
                _onArrive,
                [_grp, _wPos, _orderSeq, _unstickGrp, _consolidate, _snapRoad],
                240,
                _onArrive
            ] call CBA_fnc_waitUntilAndExecute;
        } else {
            private _startFootWithdraw = {
                params ["_g", "_dest", "_seq", "_unstickFn", "_consolidateFn", "_arriveFn", "_snapFn"];
                if (isNull _g || { (_g getVariable ["mco_curator_orderSeq", 0]) != _seq }) exitWith {};
                if (({ alive _x } count units _g) == 0) exitWith {};
                // Clear any lingering GET OUT command (e.g. after immobilized-vehicle bailout) so taskAssault moves every unit
                { if (alive _x && { vehicle _x isEqualTo _x }) then { _x doMove (getPosASL _x); }; } forEach (units _g);
                _g setBehaviour "AWARE";
                _g setSpeedMode "FULL";
                [_g, _dest, true, 35] spawn lambs_wp_fnc_taskAssault;
                [
                    {
                        params ["_g2", "", "_s2", "", "", "", "_minT"];
                        isNull _g2
                        || { (_g2 getVariable ["mco_curator_orderSeq", 0]) != _s2 }
                        || { ({ alive _x } count units _g2) == 0 }
                        || {
                            (CBA_missionTime >= _minT)
                            && { ({ alive _x && { _x getVariable ["lambs_wp_taskAssault", false] } } count units _g2) == 0 }
                            && { (_g2 getVariable ["lambs_wp_taskAssaultMembers", []]) isEqualTo [] }
                        }
                    },
                    _arriveFn,
                    [_g, _dest, _seq, _unstickFn, _consolidateFn, _snapFn, CBA_missionTime + 4],
                    240,
                    _arriveFn
                ] call CBA_fnc_waitUntilAndExecute;
            };
            if (!_onFoot) then {
                // Immobilized vehicle: bail crew under smoke, then withdraw on foot
                _grp leaveVehicle _v;
                { unassignVehicle _x; doGetOut _x; } forEach (units _grp);
                [
                    {
                        params ["_g", "", "_seq"];
                        isNull _g
                        || { (_g getVariable ["mco_curator_orderSeq", 0]) != _seq }
                        || { ({ alive _x && { vehicle _x isNotEqualTo _x } } count units _g) == 0 }
                    },
                    _startFootWithdraw,
                    [_grp, _pos, _orderSeq, _unstickGrp, _consolidate, _onArrive, _snapRoad],
                    5,
                    _startFootWithdraw
                ] call CBA_fnc_waitUntilAndExecute;
            } else {
                [_grp, _pos, _orderSeq, _unstickGrp, _consolidate, _onArrive, _snapRoad] call _startFootWithdraw;
            };
        };

        [true, "tactical_withdraw_ordered"] call _audit;
    };

    // 5. fire_signal_flare
    case "fire_signal_flare": {
        private _pos = [_cmd getOrDefault ["pos", []]] call _toPos3;
        private _col = toLowerANSI (_cmd getOrDefault ["color", "red"]);
        if (_pos isEqualTo []) exitWith { [false, "bad_pos"] call _audit; };

        private _nearEnemy = (allGroups findIf {
            (side _x in _enemySides)
            && {
                ({
                    alive _x
                    && { !(_x getVariable ["ACE_isUnconscious", false]) }
                    && { !(_x getVariable ["ace_captives_isHandcuffed", false]) }
                } count units _x) > 0
            }
            && { ((leader _x) distance2D _pos) <= 350 }
        }) >= 0;
        if (!_nearEnemy) exitWith { [false, "flare_no_nearby_enemy"] call _audit; };

        private _cls = switch (_col) do {
            case "white": { "F_40mm_White" };
            case "green": { "F_40mm_Green" };
            case "yellow": { "F_40mm_Yellow" };
            default { "F_40mm_Red" };
        };
        if (!isNil "MCO_OP_SpawnFlare") then {
            [_pos, _col, 140] call MCO_OP_SpawnFlare;
        } else {
            private _fl = createVehicle [_cls, [_pos select 0, _pos select 1, 140], [], 0, "CAN_COLLIDE"];
            _fl setVelocity [0, 0, -2];
        };
        ["ordnance", createHashMapFromArray [
            ["k", "flare"],
            ["col", _col],
            ["cls", _cls],
            ["side", str (_enemySides param [0, east])],
            ["player", false],
            ["by", "CURATOR"],
            ["dir", 0],
            ["pos", [round (_pos select 0), round (_pos select 1), round ((getTerrainHeightASL _pos) + 140)]]
        ]] call mco_curator_fnc_enqueueEvent;

        [true, format ["flare:%1", _col]] call _audit;
    };

    // 6. modulate_mortar (strictly existing live mission mortars only; supports optional group_id)
    case "modulate_mortar": {
        private _mAct = toLowerANSI (_cmd getOrDefault ["action", "pause"]);
        private _pos = [_cmd getOrDefault ["pos", []]] call _toPos3;
        private _rounds = ((_cmd getOrDefault ["rounds", 2]) max 1) min 4;
        private _mgid = _cmd getOrDefault ["group_id", -1];

        private _mortars = vehicles select {
            private _g = gunner _x;
            alive _x
            && { _x isKindOf "StaticMortar" }
            && { !isNull _g }
            && { alive _g }
            && { !(_g getVariable ["ACE_isUnconscious", false]) }
            && { !(_g getVariable ["ace_captives_isHandcuffed", false]) }
            && { isNull (_g getVariable ["bis_fnc_moduleRemoteControl_owner", objNull]) }
            && { side (group _g) in _enemySides }
            && { !(_mgid isEqualType 0 && { _mgid >= 0 }) || { ((group _g) getVariable ["mco_curator_gid", -1]) == _mgid } }
        };
        if (_mortars isEqualTo []) exitWith { [false, "no_live_mortar"] call _audit; };
        if (_mgid isEqualType 0 && { _mgid >= 0 } && { !([group (gunner (_mortars select 0))] call _hasComms) }) exitWith {
            [false, "order_no_comms"] call _audit;
        };

        if (_mAct == "pause") exitWith {
            MCO_CURATOR_MortarPauseUntil = CBA_missionTime + 120;
            private _tok = diag_tickTime;
            private _gnrs = (_mortars apply { gunner _x }) select { !isNull _x && { alive _x } };
            {
                _x setVariable ["mco_curator_pauseTok", _tok];
                _x disableAI "AUTOTARGET";
                _x disableAI "TARGET";
                doStop _x;
                _x doWatch objNull;
            } forEach _gnrs;
            [{
                params ["_gs", "_tok"];
                {
                    if (alive _x && { (_x getVariable ["mco_curator_pauseTok", -1]) isEqualTo _tok }) then {
                        _x enableAI "AUTOTARGET";
                        _x enableAI "TARGET";
                    };
                } forEach _gs;
            }, [_gnrs, _tok], 120] call CBA_fnc_waitAndExecute;
            [true, "mortar_paused_120s"] call _audit;
        };

        if (_pos isEqualTo []) exitWith { [false, "bad_pos"] call _audit; };
        if (
            (_mAct in ["suppress", "he"])
            && {
                (allGroups findIf {
                    (side _x in _enemySides)
                    && {
                        ({
                            alive _x
                            && { !(_x getVariable ["ace_captives_isHandcuffed", false]) }
                            && { (_x distance2D _pos) < 80 }
                        } count units _x) > 0
                    }
                }) >= 0
            }
        ) exitWith {
            [false, "mortar_danger_close"] call _audit;
        };
        private _fired = false;
        private _needles = switch (_mAct) do {
            case "illum": { ["illum", "flare"] };
            case "smoke": { ["smoke"] };
            default { ["he", "shell"] };
        };
        {
            private _m = _x;
            private _mags = getArtilleryAmmo [_m];
            private _pick = "";
            {
                private _ml = toLowerANSI _x;
                if ((_needles findIf { _ml find _x >= 0 }) >= 0) exitWith { _pick = _x; };
            } forEach _mags;
            if (_pick == "" && { _mAct == "suppress" || { _mAct == "he" } } && { !(_mags isEqualTo []) }) then { _pick = _mags select 0; };
            if (_pick != "" && { _pos inRangeOfArtillery [[_m], _pick] }) exitWith {
                [group (gunner _m)] call _wakeGrp;
                _m doArtilleryFire [_pos, _pick, _rounds];
                _fired = true;
            };
        } forEach _mortars;

        if (_fired) then {
            [true, format ["mortar_%1:%2rds", _mAct, _rounds]] call _audit;
        } else {
            [false, "mortar_out_of_range_or_ammo"] call _audit;
        };
    };

    // 7. civ_react_area (staggered 1-2 civs/frame, Linux-safe AWARE, one-way civilian immersion)
    case "civ_react_area": {
        private _pos = [_cmd getOrDefault ["center_pos", _cmd getOrDefault ["pos", []]]] call _toPos3;
        private _rad = ((_cmd getOrDefault ["radius", 300]) max 80) min 600;
        private _mood = toLowerANSI (_cmd getOrDefault ["mood", "shelter_indoors"]);
        if (_pos isEqualTo []) exitWith { [false, "bad_pos"] call _audit; };

        private _civs = allUnits select {
            alive _x
            && { side group _x == civilian }
            && { vehicle _x isEqualTo _x }
            && { !isPlayer _x }
            && { local _x }
            && { !(captive _x) }
            && { !(_x getVariable ["ace_captives_isHandcuffed", false]) }
            && { !(_x getVariable ["ace_captives_isSurrendering", false]) }
            && { !(_x getVariable ["ACE_isUnconscious", false]) }
            && { lifeState _x isNotEqualTo "INCAPACITATED" }
            && { !(_x getVariable ["mco_curator_locked", false]) }
            && { !((group _x) getVariable ["mco_curator_locked", false]) }
            && { _x checkAIFeature "PATH" }
            && { _x checkAIFeature "MOVE" }
            && { isNull (_x getVariable ["bis_fnc_moduleRemoteControl_owner", objNull]) }
            && { (_x distance2D _pos) <= _rad }
        };
        if (_civs isEqualTo []) exitWith { [false, "no_civs_in_radius"] call _audit; };

        [_civs, _pos, _mood, _wakeGrp] spawn {
            params ["_civs", "_pos", "_mood", "_wakeGrp"];
            private _houses = if (_mood == "shelter_indoors") then {
                nearestObjects [_pos, ["House", "Building"], 220] select { damage _x < 0.7 && { count (_x buildingPos -1) >= 2 } }
            } else {
                []
            };

            {
                if (!alive _x) then { continue };
                private _g = group _x;
                [_g] call _wakeGrp;
                _g setVariable ["lambs_danger_disableGroupAI", true];
                _x setVariable ["lambs_danger_disableAI", true];
                [_g] call CBA_fnc_clearWaypoints;
                _g setBehaviour "AWARE";
                _x forceSpeed -1;

                if (_mood == "shelter_indoors" && { !(_houses isEqualTo []) }) then {
                    private _b = selectRandom _houses;
                    private _spots = if (!isNil "MCO_OP_GetIndoorPositions") then {
                        [_b, 2] call MCO_OP_GetIndoorPositions
                    } else {
                        _b buildingPos -1
                    };
                    if !(_spots isEqualTo []) then {
                        _g setSpeedMode "FULL";
                        _x doMove (selectRandom _spots);
                    };
                } else {
                    if (_mood == "flee_away") then {
                        private _civ = _x;
                        private _dir = _pos getDir _civ;
                        private _dest = _civ getPos [220 + random 130, _dir + (random 40) - 20];
                        if (surfaceIsWater _dest) then {
                            {
                                private _cand = _civ getPos [180 + random 90, (_dir + _x) mod 360];
                                if !(surfaceIsWater _cand) exitWith { _dest = _cand; };
                            } forEach [90, -90, 135, -135, 180];
                        };
                        if !(surfaceIsWater _dest) then {
                            _g setSpeedMode "FULL";
                            _civ doMove _dest;
                        };
                    } else {
                        private _dest = _pos getPos [40 + random 120, random 360];
                        if !(surfaceIsWater _dest) then {
                            _g setSpeedMode "LIMITED";
                            _x doMove _dest;
                        };
                    };
                };
                if ((_forEachIndex mod 2) == 1) then { sleep 0.05; };
            } forEach _civs;
        };

        [true, format ["civ_react:%1(%2)", _mood, count _civs]] call _audit;
    };

    // 8. civ_divert_traffic
    case "civ_divert_traffic": {
        private _pos = [_cmd getOrDefault ["avoid_pos", _cmd getOrDefault ["pos", []]]] call _toPos3;
        private _rad = ((_cmd getOrDefault ["radius", 500]) max 150) min 800;
        if (_pos isEqualTo []) exitWith { [false, "bad_pos"] call _audit; };

        private _cars = vehicles select {
            alive _x
            && { _x isKindOf "Car" }
            && { !isNull (driver _x) }
            && { alive (driver _x) }
            && { !isPlayer (driver _x) }
            && { side (group (driver _x)) == civilian }
            && { !(captive (driver _x)) }
            && { !((driver _x) getVariable ["ace_captives_isHandcuffed", false]) }
            && { !((driver _x) getVariable ["ACE_isUnconscious", false]) }
            && { !((group (driver _x)) getVariable ["mco_curator_locked", false]) }
            && { (_x distance2D _pos) <= _rad }
        };
        if (_cars isEqualTo []) exitWith { [false, "no_civ_traffic_in_radius"] call _audit; };

        [_cars, _pos, _wakeGrp, _snapRoad] spawn {
            params ["_cars", "_pos", "_wakeGrp", "_snapRoad"];
            {
                private _v = _x;
                if (isNull _v || { !alive _v }) then { continue };
                private _drv = driver _v;
                if (isNull _drv || { !alive _drv }) then { continue };
                private _g = group _drv;
                [_g] call _wakeGrp;
                _g setVariable ["lambs_danger_disableGroupAI", true];
                _drv setVariable ["lambs_danger_disableAI", true];
                [_g] call CBA_fnc_clearWaypoints;
                _g setBehaviour "AWARE";
                if ((_v distance2D _pos) <= 180) then {
                    _v forceSpeed 0;
                    _g leaveVehicle _v;
                    private _nearB = nearestObjects [_v, ["House", "Building"], 100];
                    private _bIdx = _nearB findIf { damage _x < 0.7 && { count (_x buildingPos -1) >= 2 } };
                    if (_bIdx >= 0) then {
                        private _shelterPos = selectRandom ((_nearB select _bIdx) buildingPos -1);
                        [
                            { params ["_u"]; !alive _u || { vehicle _u isEqualTo _u } },
                            {
                                params ["_u", "_dest"];
                                if (alive _u && { vehicle _u isEqualTo _u }) then {
                                    _u forceSpeed -1;
                                    (group _u) setSpeedMode "FULL";
                                    _u doMove _dest;
                                };
                            },
                            [_drv, _shelterPos],
                            8
                        ] call CBA_fnc_waitUntilAndExecute;
                    };
                } else {
                    private _away = (_pos getDir _v) + (random 60) - 30;
                    private _detour = [_v getPos [450, _away], 250] call _snapRoad;
                    private _wp = _g addWaypoint [_detour, 0];
                    _wp setWaypointType "MOVE";
                    _wp setWaypointBehaviour "AWARE";
                    _wp setWaypointSpeed "NORMAL";
                };
                sleep 0.05;
            } forEach _cars;
        };

        [true, format ["civ_diverted:%1", count _cars]] call _audit;
    };

    // 9. spawn_ambient_world (strictly non-homing A->B, scheduled search + final buffer/LOS re-validation)
    case "spawn_ambient_world": {
        private _sKind = toLowerANSI (_cmd getOrDefault ["spawn_kind", "civ_vehicle"]);
        private _fromPos = [_cmd getOrDefault ["from_pos", []]] call _toPos3;
        private _toPos = [_cmd getOrDefault ["to_pos", []]] call _toPos3;
        if (_fromPos isEqualTo [] || { _toPos isEqualTo [] }) exitWith { [false, "bad_pos"] call _audit; };
        if (count allUnits >= 260) exitWith { [false, "ai_cap_reached"] call _audit; };

        // Pick faction-authentic enemy classes from live mission combat units (never HVTs, sleepers, triggermen, or captives)
        private _eSide = east;
        private _ePool = ["O_G_Soldier_F", "O_G_Soldier_AR_F", "O_G_Soldier_SL_F"];
        private _missionEnemies = allUnits select {
            alive _x
            && { side group _x in _enemySides }
            && { vehicle _x isEqualTo _x }
            && { !(captive _x) }
            && { !(_x getVariable ["ace_captives_isHandcuffed", false]) }
            && { !(_x getVariable ["mco_is_hvt", false]) }
            && { !(_x getVariable ["mco_is_triggerman", false]) }
            && { (combatMode group _x) isNotEqualTo "BLUE" }
            && { (primaryWeapon _x) != "" }
        };
        if !(_missionEnemies isEqualTo []) then {
            private _sample = selectRandom _missionEnemies;
            _eSide = side group _sample;
            private _sameFac = _missionEnemies select { faction _x == faction _sample };
            _ePool = (_sameFac apply { typeOf _x }) arrayIntersect (_sameFac apply { typeOf _x });
        };

        [_sKind, _fromPos, _toPos, _eSide, _ePool, _regEntities, _aid, _snapId] spawn {
            params ["_sKind", "_fromPos", "_toPos", "_eSide", "_ePool", "_regEntities", "_aid", "_snapId"];
            private _sendAudit = {
                params ["_ok", "_rsn"];
                [_aid, _snapId, "spawn_ambient_world", _ok, _rsn] call MCO_CURATOR_SendAudit;
            };

            // Scheduled search for clear road/ground spot (avoids unscheduled server frame spikes)
            private _spawnPos = _fromPos;
            if (_sKind == "civ_vehicle") then {
                private _rds = (_fromPos nearRoads 120) select { count (roadsConnectedTo _x) > 0 };
                if (_rds isEqualTo []) then { _rds = _fromPos nearRoads 120; };
                private _clearRds = _rds select { (nearestObjects [getPosATL _x, ["AllVehicles", "House"], 8]) isEqualTo [] };
                if !(_clearRds isEqualTo []) then {
                    _spawnPos = getPosATL (_clearRds select 0);
                } else {
                    if !(_rds isEqualTo []) then { _spawnPos = getPosATL (_rds select 0); };
                };
            } else {
                _spawnPos = if (!isNil "MCO_OP_FindSafePos") then {
                    [_fromPos, 0, 80, 6, 0.35] call MCO_OP_FindSafePos
                } else {
                    [_fromPos, 0, 80, 6, 0, 0.35, 0] call BIS_fnc_findSafePos
                };
            };
            sleep 0.05;

            if (surfaceIsWater _spawnPos || { (_spawnPos distance2D _fromPos) > 250 }) exitWith {
                [false, "spawn_bad_safe_pos"] call _sendAudit;
            };

            // Re-validate FINAL _spawnPos (and non-homing _toPos/corridor for enemies) against ALL living players, FOBs, RPs, and full player LOS
            private _players = (call BIS_fnc_listPlayers) select { alive _x };
            if ((_players findIf { (_x distance2D _spawnPos) < 650 }) >= 0) exitWith {
                [false, "spawn_too_close_player"] call _sendAudit;
            };
            private _homing = false;
            if (_sKind != "civ_vehicle") then {
                private _ax = _spawnPos select 0;
                private _ay = _spawnPos select 1;
                private _bx = _toPos select 0;
                private _by = _toPos select 1;
                private _dx = _bx - _ax;
                private _dy = _by - _ay;
                private _len2 = (_dx * _dx) + (_dy * _dy);
                {
                    if ((_x distance2D _toPos) < 650) exitWith { _homing = true; };
                    if (_len2 > 1) then {
                        private _pp = getPosASL _x;
                        private _tProj = ((((_pp select 0) - _ax) * _dx + ((_pp select 1) - _ay) * _dy) / _len2) max 0 min 1;
                        private _cx = _ax + (_tProj * _dx);
                        private _cy = _ay + (_tProj * _dy);
                        if (([_cx, _cy, 0] distance2D _pp) < 350) exitWith { _homing = true; };
                    };
                } forEach _players;
            };
            if (_homing) exitWith {
                [false, "spawn_homing_to_player"] call _sendAudit;
            };
            private _fobs = missionNamespace getVariable ["mco_fobs", []];
            if ((_fobs findIf { private _o = _x param [0, objNull]; !isNull _o && { (_o distance2D _spawnPos) < 400 } }) >= 0) exitWith {
                [false, "spawn_too_close_fob"] call _sendAudit;
            };
            private _rpTooClose = false;
            private _rpMap = missionNamespace getVariable ["mco_rallyPoints", createHashMap];
            if (_rpMap isEqualType createHashMap) then {
                {
                    private _d = _y param [0, objNull];
                    if (!isNull _d && { (_d distance2D _spawnPos) < 400 }) exitWith { _rpTooClose = true; };
                } forEach _rpMap;
            };
            if (_rpTooClose) exitWith { [false, "spawn_too_close_rp"] call _sendAudit; };

            private _candASL = [_spawnPos select 0, _spawnPos select 1, (getTerrainHeightASL _spawnPos) + 2.0];
            private _seenByPlayer = false;
            {
                if (alive _x && { (lineIntersectsSurfaces [eyePos _x, _candASL, _x, objNull, true, 1, "VIEW", "GEOM"]) isEqualTo [] }) exitWith {
                    _seenByPlayer = true;
                };
                if ((_forEachIndex mod 5) == 4) then { sleep 0.02; };
            } forEach _players;
            if (_seenByPlayer) exitWith { [false, "spawn_in_player_los"] call _sendAudit; };

            private _objs = [];
            private _grp = grpNull;

            if (_sKind == "civ_vehicle") then {
                _grp = createGroup [civilian, true];
                _grp setVariable ["lambs_danger_disableGroupAI", true];
                _grp setVariable ["mco_curator_origin", "ambient_spawn"];
                private _vehCls = selectRandom ["C_Offroad_01_F", "C_Hatchback_01_F", "C_Van_01_transport_F"];
                private _v = createVehicle [_vehCls, _spawnPos, [], 0, "NONE"];
                _v setDir (_spawnPos getDir _toPos);
                _objs pushBack _v;
                sleep 0.1;
                private _drv = _grp createUnit ["C_man_1", _spawnPos, [], 0, "NONE"];
                _drv setVariable ["lambs_danger_disableAI", true];
                _drv assignAsDriver _v;
                _drv moveInDriver _v;
                _grp addVehicle _v;
                _objs pushBack _drv;
            } else {
                _grp = createGroup [_eSide, true];
                _grp setVariable ["mco_curator_origin", "ambient_spawn"];
                private _cnt = if (_sKind == "enemy_scout_pair") then { 2 } else { 3 };
                for "_i" from 1 to _cnt do {
                    private _u = _grp createUnit [selectRandom _ePool, _spawnPos vectorAdd [_i * 2, 0, 0], [], 0, "NONE"];
                    _objs pushBack _u;
                    sleep 0.1;
                };
                isNil {
                    private _meta = missionNamespace getVariable ["MCO_CURATOR_Meta", createHashMap];
                    _meta set ["ambientSpawns", (_meta getOrDefault ["ambientSpawns", 0]) + 1];
                    MCO_CURATOR_Meta = _meta;
                };
            };

            isNil { [_grp, false] call mco_curator_fnc_assignGid; };
            [_objs, [_grp]] call _regEntities;

            _grp setBehaviour "AWARE";
            _grp setSpeedMode "LIMITED";
            private _wpDest = _toPos;
            if (_sKind == "civ_vehicle") then {
                private _toRds = (_toPos nearRoads 200) select { count (roadsConnectedTo _x) > 0 };
                if (_toRds isEqualTo []) then { _toRds = _toPos nearRoads 400; };
                if !(_toRds isEqualTo []) then {
                    private _bestR = _toRds select 0;
                    private _bestRD = _bestR distance2D _toPos;
                    {
                        private _d = _x distance2D _toPos;
                        if (_d < _bestRD) then { _bestR = _x; _bestRD = _d; };
                    } forEach _toRds;
                    private _rp = getPosATL _bestR;
                    _wpDest = [_rp select 0, _rp select 1, 0];
                };
            };
            private _wp = _grp addWaypoint [_wpDest, if (_sKind == "civ_vehicle") then { 0 } else { 30 }];
            _wp setWaypointType "MOVE";
            _wp setWaypointBehaviour "AWARE";
            _wp setWaypointSpeed "LIMITED";

            [true, format ["ambient_spawned:%1", _sKind]] call _sendAudit;

            // Auto-despawn if left >2.5 km behind all players untouched & out of LOS
            while { !isNull _grp && { ({ alive _x } count units _grp) > 0 } } do {
                sleep 30;
                if (isNull _grp) exitWith {};
                private _ldr = leader _grp;
                if (isNull _ldr || { behaviour _ldr == "COMBAT" }) then { continue };
                private _ps = (call BIS_fnc_listPlayers) select { alive _x };
                if (_ps isEqualTo []) then { continue };
                private _minD = 99999;
                { _minD = _minD min (_x distance2D _ldr); } forEach _ps;
                if (_minD > 2500) exitWith {
                    { if (!isNull _x) then { deleteVehicle _x; }; } forEach _objs;
                    deleteGroup _grp;
                };
            };
        };
    };

    // 11. stand_down_group (deterministic combat-intensity cooldown -> AWARE + resume patrol/garrison)
    case "stand_down_group": {
        private _grp = [_cmd getOrDefault ["group_id", -1]] call _findGrp;
        private _duty = toUpperANSI (_cmd getOrDefault ["duty", "GARRISON"]);
        private _homePos = [_cmd getOrDefault ["home_pos", []]] call _toPos3;
        private _prot = [_grp] call _isProtected;
        if (_prot != "") exitWith { [false, _prot] call _audit; };

        // Live safety check: abort if group had fresh visual contact with players (or their vehicles) in last 30s
        private _players = (call BIS_fnc_listPlayers) select { alive _x && { side group _x == west } };
        private _ldr = leader _grp;
        private _freshContact = false;
        {
            private _pv = vehicle _x;
            private _cands = if (_pv isNotEqualTo _x) then { [_x, _pv] } else { [_x] };
            {
                if ((_grp knowsAbout _x) >= 1.5) then {
                    private _tk = _ldr targetKnowledge _x;
                    private _tSeen = _tk select 2;
                    private _pErr = _tk select 5;
                    if (_tSeen > 0 && { (time - _tSeen) <= 30 } && { _pErr < 25 }) exitWith { _freshContact = true; };
                };
            } forEach _cands;
            if (_freshContact) exitWith {};
        } forEach _players;
        if (_freshContact) exitWith {
            [false, "still_in_contact"] call _audit;
        };

        if (_homePos isEqualTo []) then { _homePos = getPosATL _ldr; };

        [_grp] call _wakeGrp;
        [_grp] call _bumpOrderSeq;
        [_grp] call CBA_fnc_clearWaypoints;
        _grp = [_grp, true, true] call lambs_wp_fnc_taskReset;
        [_grp, "AUTO"] call _unstickGrp;
        { _x doWatch objNull; } forEach (units _grp);
        {
            _grp forgetTarget _x;
            if ((vehicle _x) isNotEqualTo _x) then { _grp forgetTarget (vehicle _x); };
        } forEach _players;
        _grp setBehaviourStrong "AWARE";
        _grp setCombatMode "YELLOW";
        _grp setSpeedMode "LIMITED";

        private _onFoot = (vehicle _ldr) isEqualTo _ldr;
        private _landVeh = [_grp] call _isLandVeh;
        if (_duty == "PATROL") then {
            if (_landVeh) then {
                [_grp, _homePos, 150, _snapRoad] call _addRoadPatrol;
                _grp setBehaviour "AWARE";
                _grp setSpeedMode "LIMITED";
            } else {
                [_grp, _homePos, 150, 4, [], true] call lambs_wp_fnc_taskPatrol;
                _grp setBehaviour "AWARE";
                _grp setSpeedMode "LIMITED";
                { _x setWaypointBehaviour "AWARE"; _x setWaypointSpeed "LIMITED"; } forEach (waypoints _grp);
            };
        } else {
            if (
                _duty == "GARRISON"
                && { _onFoot }
                && {
                    ((nearestObjects [_homePos, ["House", "Building"], 90]) findIf {
                        damage _x < 0.7 && { count (_x buildingPos -1) >= 2 }
                    }) >= 0
                }
            ) then {
                [_grp, _homePos, 85, [], false, false, -1, false] call lambs_wp_fnc_taskGarrison;
                _grp setBehaviour "AWARE";
            } else {
                private _hPos = if (_landVeh) then { [_homePos, 250] call _snapRoad } else { _homePos };
                private _wp1 = _grp addWaypoint [_hPos, if (_landVeh) then { 0 } else { 20 }];
                _wp1 setWaypointType "MOVE";
                _wp1 setWaypointBehaviour "AWARE";
                _wp1 setWaypointSpeed "LIMITED";
                private _wp2 = _grp addWaypoint [_hPos, if (_landVeh) then { 0 } else { 25 }];
                _wp2 setWaypointType (if (_landVeh) then { "HOLD" } else { "GUARD" });
                _wp2 setWaypointBehaviour "AWARE";
            };
        };

        [true, format ["stand_down:%1", _duty]] call _audit;
    };

    // 12. local_react (deterministic local initiative: brace / relax / stand_to / march_to_guns / release_and_cover)
    case "local_react": {
        private _grp = [_cmd getOrDefault ["group_id", -1]] call _findGrp;
        private _reaction = _cmd getOrDefault ["reaction", ""];
        private _pos = [_cmd getOrDefault ["pos", []]] call _toPos3;
        private _dismount = _cmd getOrDefault ["dismount", false];
        private _lvl = toUpperANSI (_cmd getOrDefault ["level", "ALERTED"]);
        private _guard = [_grp] call _canReceiveIntel;
        if (_guard != "") exitWith { [false, _guard] call _audit; };
        private _alive = (units _grp) select { alive _x };
        private _ldr = leader _grp;
        // Never blow a true-side sleeper's, suicide bomber's, or explicit triggerman's hold-fire/covert state
        if (
            (combatMode _grp) == "BLUE"
            || { (behaviour _ldr) == "CARELESS" }
            || { !(_ldr checkAIFeature "TARGET") }
            || { !(_ldr checkAIFeature "AUTOCOMBAT") }
            || { (_alive findIf { _x getVariable ["mco_is_triggerman", false] }) >= 0 }
        ) exitWith {
            [false, "sleeper_hold_fire"] call _audit;
        };
        if (_pos isEqualTo [] && { _reaction != "relax" }) exitWith { [false, "bad_pos"] call _audit; };
        private _moves = _reaction in ["march_to_guns", "release_and_cover"];
        private _ldrVeh = vehicle _ldr;
        if (_moves && { _ldrVeh isKindOf "Air" }) exitWith { [false, "in_transit_air"] call _audit; };
        if (
            _moves
            && { _ldrVeh isNotEqualTo _ldr }
            && { !(_ldrVeh isKindOf "StaticWeapon") }
            && {
                ({
                    (_x isEqualTo (driver _ldrVeh))
                    || { _x isEqualTo (gunner _ldrVeh) }
                    || { _x isEqualTo (commander _ldrVeh) }
                    || { _x isEqualTo (effectiveCommander _ldrVeh) }
                } count _alive) == 0
            }
        ) exitWith {
            [false, "in_transit_cargo"] call _audit;
        };
        if (_moves && { _ldrVeh isNotEqualTo _ldr } && { _grp getVariable ["mco_curator_qrf_transit", false] }) exitWith {
            [false, "in_transit_qrf"] call _audit;
        };
        private _eff = _alive select {
            !isPlayer _x
            && { !(_x getVariable ["ACE_isUnconscious", false]) }
            && { lifeState _x isNotEqualTo "INCAPACITATED" }
            && { !(captive _x) }
            && { !(_x getVariable ["ace_captives_isHandcuffed", false]) }
            && { !(_x getVariable ["ace_captives_isSurrendering", false]) }
            && { isNull (_x getVariable ["bis_fnc_moduleRemoteControl_owner", objNull]) }
        };
        if (_eff isEqualTo []) exitWith { [false, "no_effective_units"] call _audit; };

        [_grp] call _wakeGrp;
        private _reactOk = true;
        switch (_reaction) do {
            case "brace": {
                _grp setBehaviour "COMBAT";
                private _bldgGar = _grp getVariable ["mco_is_bldg_garrison", false];
                private _watchPos = [_pos select 0, _pos select 1, 1.5];
                {
                    private _onFoot = (vehicle _x) isEqualTo _x;
                    private _eye = eyePos _x;
                    if (
                        !_bldgGar
                        && { _onFoot }
                        && { (unitPos _x) == "UP" }
                        && { ((getPosATL _x) select 2) < 2.5 }
                        && { !(lineIntersects [_eye, _eye vectorAdd [0, 0, 6], _x]) }
                    ) then {
                        _x setVariable ["mco_curator_preBracePos", "UP"];
                        _x setUnitPos "MIDDLE";
                    };
                    private _dir2d = vectorNormalized [(_pos select 0) - (_eye select 0), (_pos select 1) - (_eye select 1), 0];
                    if (
                        !_onFoot
                        || { (_x distance2D _pos) > 3 && { !(lineIntersects [_eye, _eye vectorAdd (_dir2d vectorMultiply 5), _x]) } }
                    ) then {
                        _x doWatch _watchPos;
                    };
                } forEach _eff;
            };
            case "relax": {
                private _players = (call BIS_fnc_listPlayers) select { alive _x && { side group _x == west } };
                private _freshContact = false;
                {
                    private _pv = vehicle _x;
                    private _cands = if (_pv isNotEqualTo _x) then { [_x, _pv] } else { [_x] };
                    {
                        if ((_grp knowsAbout _x) >= 1.5) then {
                            private _tk = _ldr targetKnowledge _x;
                            private _tSeen = _tk select 2;
                            private _pErr = _tk select 5;
                            if (_tSeen > 0 && { (time - _tSeen) <= 30 } && { _pErr < 25 }) exitWith { _freshContact = true; };
                        };
                    } forEach _cands;
                    if (_freshContact) exitWith {};
                } forEach _players;
                if (_freshContact) then {
                    _reactOk = false;
                    [false, "still_in_contact"] call _audit;
                } else {
                    {
                        _grp forgetTarget _x;
                        if ((vehicle _x) isNotEqualTo _x) then { _grp forgetTarget (vehicle _x); };
                    } forEach _players;
                    _grp setBehaviourStrong "AWARE";
                    {
                        _x doWatch objNull;
                        private _prePos = _x getVariable ["mco_curator_preBracePos", ""];
                        if (_prePos != "" && { (vehicle _x) isEqualTo _x }) then {
                            _x setUnitPos _prePos;
                        };
                        _x setVariable ["mco_curator_preBracePos", nil];
                    } forEach _eff;
                };
            };
            case "stand_to": {
                if (_lvl == "ALERTED") then {
                    _grp setBehaviour "COMBAT";
                } else {
                    if ((behaviour _ldr) isNotEqualTo "COMBAT") then {
                        _grp setBehaviour "AWARE";
                    };
                };
                _grp setCombatMode "YELLOW";
                private _watchPos = [_pos select 0, _pos select 1, 1.5];
                {
                    private _onFoot = (vehicle _x) isEqualTo _x;
                    private _eye = eyePos _x;
                    private _dir2d = vectorNormalized [(_pos select 0) - (_eye select 0), (_pos select 1) - (_eye select 1), 0];
                    if (
                        !_onFoot
                        || {
                            (_lvl == "ALERTED" || { abs (speed _x) < 0.5 })
                            && { (_x distance2D _pos) > 3 }
                            && { !(lineIntersects [_eye, _eye vectorAdd (_dir2d vectorMultiply 5), _x]) }
                        }
                    ) then {
                        _x doWatch _watchPos;
                    };
                } forEach _eff;
            };
            case "march_to_guns";
            case "release_and_cover": {
                private _orderSeq = [_grp] call _bumpOrderSeq;
                // Full unpin sequence for posted / garrisoned satellites (no-op on free groups; skips captives/uncon)
                _grp setVariable ["lambs_danger_disableGroupAI", false, true];
                _grp setVariable ["mco_is_bldg_garrison", false];
                {
                    _x setVariable ["lambs_danger_disableAI", false, true];
                    _x setVariable ["mco_curator_preBracePos", nil];
                    _x enableAI "PATH";
                    _x doWatch objNull;
                } forEach _eff;
                if (_dismount) then {
                    private _vehs = [];
                    {
                        private _uv = vehicle _x;
                        if (_uv isNotEqualTo _x) then {
                            _vehs pushBackUnique _uv;
                            unassignVehicle _x;
                            [_x] orderGetIn false;
                            moveOut _x;
                        };
                    } forEach _eff;
                    { _grp leaveVehicle _x; } forEach _vehs;
                };
                _grp enableAttack true;
                { _x setUnitPos "AUTO"; _x doFollow (leader _grp); } forEach _eff;
                [_grp] call CBA_fnc_clearWaypoints;
                _grp = [_grp, true, true] call lambs_wp_fnc_taskReset;
                [_grp, "AUTO"] call _unstickGrp;
                {
                    if (
                        (captive _x)
                        || { _x getVariable ["ace_captives_isHandcuffed", false] }
                        || { _x getVariable ["ace_captives_isSurrendering", false] }
                    ) then {
                        doStop _x;
                    };
                } forEach _alive;
                _grp enableAttack true;
                _grp setBehaviourStrong "AWARE";
                _grp setCombatMode "YELLOW";
                _grp setSpeedMode "NORMAL";

                private _landVeh = !_dismount && { [_grp] call _isLandVeh };
                private _tPos = if (_landVeh) then { [_pos, 250] call _snapRoad } else { _pos };
                if (_reaction == "march_to_guns") then {
                    private _wpM = _grp addWaypoint [_tPos, if (_landVeh) then { 0 } else { 25 }];
                    _wpM setWaypointType "MOVE";
                    _wpM setWaypointBehaviour "AWARE";
                    _wpM setWaypointSpeed "NORMAL";
                    _wpM setWaypointCompletionRadius (if (_landVeh) then { 25 } else { 40 });
                    private _wpS = _grp addWaypoint [_tPos, if (_landVeh) then { 0 } else { 60 }];
                    _wpS setWaypointType "SAD";
                    _wpS setWaypointBehaviour "COMBAT";
                    _wpS setWaypointSpeed "LIMITED";
                } else {
                    private _wpC = _grp addWaypoint [_tPos, if (_landVeh) then { 0 } else { 20 }];
                    _wpC setWaypointType "MOVE";
                    _wpC setWaypointBehaviour "AWARE";
                    _wpC setWaypointSpeed "NORMAL";
                    _wpC setWaypointCompletionRadius (if (_landVeh) then { 25 } else { 35 });
                    private _wpH = _grp addWaypoint [_tPos, if (_landVeh) then { 0 } else { 25 }];
                    _wpH setWaypointType "HOLD";
                    _wpH setWaypointBehaviour "AWARE";
                    if (!_landVeh) then {
                        [
                            {
                                params ["_g", "_dest", "_seq"];
                                isNull _g
                                || { (_g getVariable ["mco_curator_orderSeq", 0]) != _seq }
                                || { ({ alive _x } count units _g) == 0 }
                                || { ((leader _g) distance2D _dest) <= 90 }
                            },
                            {
                                params ["_g", "_dest", "_seq"];
                                if (isNull _g || { (_g getVariable ["mco_curator_orderSeq", 0]) != _seq }) exitWith {};
                                if (_g getVariable ["mco_curator_locked", false]) exitWith {};
                                if (({ alive _x } count units _g) == 0) exitWith {};
                                private _l = leader _g;
                                if ((vehicle _l) isNotEqualTo _l || { (behaviour _l) == "COMBAT" }) exitWith {};
                                private _hasBld = ((nearestObjects [_dest, ["House", "Building"], 80]) findIf {
                                    damage _x < 0.7 && { count (_x buildingPos -1) >= 2 }
                                }) >= 0;
                                if (_hasBld) then {
                                    [_g, _dest, 80, [], false, false, -1, false] call lambs_wp_fnc_taskGarrison;
                                    _g setBehaviour "AWARE";
                                    _g enableAttack true;
                                };
                            },
                            [_grp, _tPos, _orderSeq],
                            420,
                            {}
                        ] call CBA_fnc_waitUntilAndExecute;
                    };
                };
            };
            default {
                _reactOk = false;
                [false, format ["unknown_reaction:%1", _reaction]] call _audit;
            };
        };
        if (_reactOk) then {
            [true, format ["local_react:%1", _reaction]] call _audit;
        };
    };

    default {
        [false, format ["unknown_action:%1", _kind]] call _audit;
    };
};
