params ["_cmd"];
if (!isServer || {!(_cmd isEqualType createHashMap)}) exitWith {};

private _aid = _cmd getOrDefault ["action_id", ""];
private _kind = _cmd getOrDefault ["kind", ""];
private _snapId = _cmd getOrDefault ["snapshot_id", -1];
private _cmdTime = _cmd getOrDefault ["t", CBA_missionTime];

private _audit = {
    params ["_ok", "_reason"];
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

if (_kind == "noop") exitWith {
    [true, "noop"] call _audit;
};

// 1. Snapshot staleness & server FPS gate
private _maxAge = missionNamespace getVariable ["MCO_CURATOR_MaxActionAge", 45];
if ((CBA_missionTime - _cmdTime) > _maxAge) exitWith {
    [false, format ["stale_snapshot:%1s", round (CBA_missionTime - _cmdTime)]] call _audit;
};
if (diag_fps < 25) exitWith {
    [false, format ["low_fps:%1", round diag_fps]] call _audit;
};

// Shared helpers
private _findGrp = {
    params ["_gid"];
    private _found = grpNull;
    {
        if ((_x getVariable ["mco_curator_gid", -1]) == _gid) exitWith { _found = _x; };
    } forEach allGroups;
    _found
};

private _isProtected = {
    params ["_grp"];
    if (isNull _grp) exitWith { "group_null" };
    private _alive = (units _grp) select { alive _x };
    if (_alive isEqualTo []) exitWith { "group_dead" };
    if (_grp getVariable ["mco_curator_locked", false]) exitWith { "group_locked" };
    if (_grp getVariable ["lambs_danger_disableGroupAI", false]) exitWith { "lambs_disabled_locked" };
    private _ldr = leader _grp;
    if !(_ldr checkAIFeature "PATH") exitWith { "pinned_no_path" };
    if (({ _x getVariable ["ace_captives_isHandcuffed", false] } count _alive) == count _alive) exitWith { "captives" };
    private _v = vehicle _ldr;
    if (_v isKindOf "StaticWeapon") exitWith { "static_crew" };
    // Respect in-transit SCRIPTED_QRF (airborne heli or fast convoy) until dismount/arrival
    if (_v isKindOf "Air") exitWith { "in_transit_air" };
    if (_v isNotEqualTo _ldr && { (abs (speed _v)) > 6 } && { (_grp getVariable ["mco_curator_qrf_transit", false]) }) exitWith { "in_transit_qrf" };
    ""
};

private _unstickGrp = {
    params ["_grp", ["_stance", "AUTO"]];
    {
        if (alive _x && { vehicle _x isEqualTo _x }) then {
            if (!isNil "MCO_OP_UnstickUnit") then {
                [_x, _stance] call MCO_OP_UnstickUnit;
            } else {
                [_x, ""] remoteExec ["switchMove", 0];
                _x setUnitPos _stance;
                _x forceSpeed -1;
            };
        };
    } forEach (units _grp);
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

// === Dispatch closed 10-action palette ===
switch (_kind) do {

    // 1. relay_radio_intel (direct reveal, respecting lambs_main_radioDisabled = true)
    case "relay_radio_intel": {
        private _fg = [_cmd getOrDefault ["from_group", -1]] call _findGrp;
        private _tg = [_cmd getOrDefault ["to_group", -1]] call _findGrp;
        private _pos = [_cmd getOrDefault ["pos", []]] call _toPos3;
        if (isNull _fg || { isNull _tg }) exitWith { [false, "relay_group_missing"] call _audit; };
        if (({ alive _x } count units _fg) == 0 || { ({ alive _x } count units _tg) == 0 }) exitWith { [false, "relay_group_dead"] call _audit; };

        private _delay = ((_cmd getOrDefault ["delay_s", 20]) max 5) min 90;
        private _tier = _cmd getOrDefault ["tier", "NORM"];
        private _revealVal = switch (_tier) do {
            case "LOW": { 1.6 };
            case "HIGH": { 2.6 };
            case "SUPER": { 3.2 };
            default { 2.0 };
        };

        [{
            params ["_fg", "_tg", "_pos", "_revealVal", "_aid", "_snapId"];
            if (isNull _fg || { isNull _tg }) exitWith {};
            private _fAlive = (units _fg) select { alive _x && { !(_x getVariable ["ACE_isUnconscious", false]) } };
            private _tAlive = (units _tg) select { alive _x && { !(_x getVariable ["ACE_isUnconscious", false]) } };
            if (_fAlive isEqualTo [] || { _tAlive isEqualTo [] }) exitWith {
                [createHashMapFromArray [
                    ["k", "action_audit"], ["t", CBA_missionTime], ["action_id", _aid],
                    ["snapshot_id", _snapId], ["kind", "relay_radio_intel"],
                    ["ok", false], ["reason", "relay_sender_killed_during_delay"]
                ]] call mco_curator_fnc_sendPacket;
            };

            private _players = (call BIS_fnc_listPlayers) select { alive _x && { side group _x == west } };
            private _near = if (_pos isNotEqualTo []) then {
                _players select { (_x distance2D _pos) <= 450 }
            } else {
                []
            };
            if (behaviour (leader _tg) isNotEqualTo "CARELESS") then {
                _tg setBehaviour "COMBAT";
            };
            if !(_near isEqualTo []) then {
                { _tg reveal [_x, _revealVal]; } forEach (_near select [0, 3]);
            };
            if (_pos isNotEqualTo []) then {
                (leader _tg) doWatch [_pos select 0, _pos select 1, (getTerrainHeightASL _pos) + 1.5];
            };
        }, [_fg, _tg, _pos, _revealVal, _aid, _snapId], _delay] call CBA_fnc_waitAndExecute;

        [true, format ["relay_scheduled:%1s", round _delay]] call _audit;
    };

    // 2. dispatch_investigate
    case "dispatch_investigate": {
        private _grp = [_cmd getOrDefault ["group_id", -1]] call _findGrp;
        private _pos = [_cmd getOrDefault ["pos", []]] call _toPos3;
        if (_pos isEqualTo []) exitWith { [false, "bad_pos"] call _audit; };
        private _prot = [_grp] call _isProtected;
        if (_prot != "") exitWith { [false, _prot] call _audit; };
        if (behaviour (leader _grp) == "COMBAT") exitWith { [false, "already_in_combat"] call _audit; };

        _grp = [_grp, true, true] call lambs_wp_fnc_taskReset;
        [_grp, "AUTO"] call _unstickGrp;
        _grp setBehaviour "AWARE";
        _grp setSpeedMode "LIMITED";
        _grp setCombatMode "YELLOW";

        private _wp1 = _grp addWaypoint [_pos, 35];
        _wp1 setWaypointType "MOVE";
        _wp1 setWaypointBehaviour "AWARE";
        _wp1 setWaypointSpeed "LIMITED";
        _wp1 setWaypointCompletionRadius 45;

        private _wp2 = _grp addWaypoint [_pos, 40];
        _wp2 setWaypointType "SAD";
        _wp2 setWaypointBehaviour "AWARE";

        [true, "investigate_dispatched"] call _audit;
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

        _grp = [_grp, true, true] call lambs_wp_fnc_taskReset;
        [_grp, "AUTO"] call _unstickGrp;
        _grp setBehaviour "AWARE";

        private _orderOk = true;
        switch (_order) do {
            case "patrol_shift": {
                [_grp, _pos, _rad, 4, [], true] call lambs_wp_fnc_taskPatrol;
                _grp setBehaviour "AWARE";
                _grp setSpeedMode "LIMITED";
                { _x setWaypointBehaviour "AWARE"; _x setWaypointSpeed "LIMITED"; } forEach (waypoints _grp);
            };
            case "creep_flank": {
                [_grp, _rad, 30, [], _pos, true] spawn lambs_wp_fnc_taskCreep;
            };
            case "hunt_area": {
                [_grp, _rad, 45, [], _pos, true] spawn lambs_wp_fnc_taskHunt;
            };
            case "cqb_clear": {
                [_grp, _pos, _rad min 150, 21] spawn lambs_wp_fnc_taskCQB;
            };
            case "assault_pos": {
                [_grp, _pos, false, 20] spawn lambs_wp_fnc_taskAssault;
            };
            case "defend_garrison": {
                [_grp, _pos, _rad min 120, [], false] call lambs_wp_fnc_taskGarrison;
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

        private _ldr = leader _grp;
        if (_popSmoke) then {
            // Pop 1 smoke canister ~12m opposite fallback direction
            private _awayDir = (_ldr getDir _pos) + 180;
            private _smokePos = _ldr getPos [12, _awayDir];
            private _smk = createVehicle ["SmokeShell", _smokePos, [], 0, "CAN_COLLIDE"];
            _smk setVelocity [sin _awayDir * 3, cos _awayDir * 3, 2];
        };

        _grp = [_grp, true, true] call lambs_wp_fnc_taskReset;
        [_grp, "AUTO"] call _unstickGrp;
        _grp setBehaviour "AWARE";
        _grp setSpeedMode "FULL";
        [_grp, _pos, true, 25] spawn lambs_wp_fnc_taskAssault;

        [true, "tactical_withdraw_ordered"] call _audit;
    };

    // 5. fire_signal_flare
    case "fire_signal_flare": {
        private _pos = [_cmd getOrDefault ["pos", []]] call _toPos3;
        private _col = toLowerANSI (_cmd getOrDefault ["color", "red"]);
        if (_pos isEqualTo []) exitWith { [false, "bad_pos"] call _audit; };

        private _nearEnemy = (allGroups findIf {
            (side _x in [east, independent])
            && { ({ alive _x } count units _x) > 0 }
            && { ((leader _x) distance2D _pos) <= 350 }
        }) >= 0;
        if (!_nearEnemy) exitWith { [false, "flare_no_nearby_enemy"] call _audit; };

        if (!isNil "MCO_OP_SpawnFlare") then {
            [_pos, _col, 140] call MCO_OP_SpawnFlare;
        } else {
            private _cls = switch (_col) do {
                case "white": { "F_40mm_White" };
                case "green": { "F_40mm_Green" };
                case "yellow": { "F_40mm_Yellow" };
                default { "F_40mm_Red" };
            };
            private _fl = createVehicle [_cls, [_pos select 0, _pos select 1, 140], [], 0, "CAN_COLLIDE"];
            _fl setVelocity [0, 0, -2];
        };

        [true, format ["flare:%1", _col]] call _audit;
    };

    // 6. modulate_mortar (strictly existing live mission mortars only)
    case "modulate_mortar": {
        private _mAct = toLowerANSI (_cmd getOrDefault ["action", "pause"]);
        private _pos = [_cmd getOrDefault ["pos", []]] call _toPos3;
        private _rounds = ((_cmd getOrDefault ["rounds", 2]) max 1) min 4;

        private _mortars = vehicles select {
            alive _x
            && { _x isKindOf "StaticMortar" }
            && { alive (gunner _x) }
            && { side (group (gunner _x)) in [east, independent] }
        };
        if (_mortars isEqualTo []) exitWith { [false, "no_live_mortar"] call _audit; };

        if (_mAct == "pause") exitWith {
            MCO_CURATOR_MortarPauseUntil = CBA_missionTime + 120;
            { doStop (gunner _x); } forEach _mortars;
            [true, "mortar_paused_120s"] call _audit;
        };

        if (_pos isEqualTo []) exitWith { [false, "bad_pos"] call _audit; };
        private _fired = false;
        private _needle = switch (_mAct) do {
            case "illum": { "illum" };
            case "smoke": { "smoke" };
            default { "he" };
        };
        {
            private _m = _x;
            private _mags = getArtilleryAmmo [_m];
            private _pick = "";
            {
                if ((toLowerANSI _x) find _needle >= 0) exitWith { _pick = _x; };
            } forEach _mags;
            if (_pick == "" && { _needle == "he" } && { !(_mags isEqualTo []) }) then { _pick = _mags select 0; };
            if (_pick != "" && { _pos inRangeOfArtillery [[_m], _pick] }) exitWith {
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
            && { (_x distance2D _pos) <= _rad }
        };
        if (_civs isEqualTo []) exitWith { [false, "no_civs_in_radius"] call _audit; };

        [_civs, _pos, _mood] spawn {
            params ["_civs", "_pos", "_mood"];
            private _houses = if (_mood == "shelter_indoors") then {
                nearestObjects [_pos, ["House", "Building"], 220] select { damage _x < 0.7 && { count (_x buildingPos -1) >= 2 } }
            } else {
                []
            };

            {
                if (!alive _x) then { continue };
                private _g = group _x;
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
                        private _dir = _pos getDir _x;
                        private _dest = _x getPos [220 + random 130, _dir + (random 40) - 20];
                        _g setSpeedMode "FULL";
                        _x doMove _dest;
                    } else {
                        private _dest = _pos getPos [40 + random 120, random 360];
                        _g setSpeedMode "LIMITED";
                        _x doMove _dest;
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
            && { side (group (driver _x)) == civilian }
            && { (_x distance2D _pos) <= _rad }
        };
        if (_cars isEqualTo []) exitWith { [false, "no_civ_traffic_in_radius"] call _audit; };

        {
            private _v = _x;
            private _drv = driver _v;
            private _g = group _drv;
            [_g] call CBA_fnc_clearWaypoints;
            _g setBehaviour "AWARE";
            if ((_v distance2D _pos) <= 180) then {
                _v forceSpeed 0;
                _g leaveVehicle _v;
                private _blds = nearestObjects [_v, ["House"], 100] select { damage _x < 0.7 && { count (_x buildingPos -1) >= 2 } };
                if !(_blds isEqualTo []) then {
                    _drv doMove (selectRandom ((_blds select 0) buildingPos -1));
                };
            } else {
                private _away = (_pos getDir _v) + (selectRandom [-75, 75]);
                private _detour = _v getPos [450, _away];
                private _nr = _detour nearRoads 120;
                if !(_nr isEqualTo []) then { _detour = getPosATL (_nr select 0); };
                private _wp = _g addWaypoint [_detour, 20];
                _wp setWaypointType "MOVE";
                _wp setWaypointBehaviour "AWARE";
                _wp setWaypointSpeed "NORMAL";
            };
        } forEach _cars;

        [true, format ["civ_diverted:%1", count _cars]] call _audit;
    };

    // 9. spawn_ambient_world (strictly non-homing A->B, isolated, out of LOS, staggered, far-despawned)
    case "spawn_ambient_world": {
        private _sKind = toLowerANSI (_cmd getOrDefault ["spawn_kind", "civ_vehicle"]);
        private _fromPos = [_cmd getOrDefault ["from_pos", []]] call _toPos3;
        private _toPos = [_cmd getOrDefault ["to_pos", []]] call _toPos3;
        if (_fromPos isEqualTo [] || { _toPos isEqualTo [] }) exitWith { [false, "bad_pos"] call _audit; };
        if (count allUnits >= 140) exitWith { [false, "ai_cap_reached"] call _audit; };

        // Hard safety buffer from all players, FOBs, and Rally Points
        private _players = (call BIS_fnc_listPlayers) select { alive _x };
        if ((_players findIf { (_x distance2D _fromPos) < 650 }) >= 0) exitWith {
            [false, "spawn_too_close_player"] call _audit;
        };
        private _fobs = missionNamespace getVariable ["mco_fobs", []];
        if ((_fobs findIf { private _o = _x param [0, objNull]; !isNull _o && { (_o distance2D _fromPos) < 400 } }) >= 0) exitWith {
            [false, "spawn_too_close_fob"] call _audit;
        };
        private _rpTooClose = false;
        private _rpMap = missionNamespace getVariable ["mco_rallyPoints", createHashMap];
        if (_rpMap isEqualType createHashMap) then {
            {
                private _d = _y param [0, objNull];
                if (!isNull _d && { (_d distance2D _fromPos) < 400 }) exitWith { _rpTooClose = true; };
            } forEach _rpMap;
        };
        if (_rpTooClose) exitWith { [false, "spawn_too_close_rp"] call _audit; };

        // Zero player LOS check (capped <= 10 rays)
        private _candASL = [_fromPos select 0, _fromPos select 1, (getTerrainHeightASL _fromPos) + 2.0];
        private _seenByPlayer = false;
        {
            if ((lineIntersectsSurfaces [eyePos _x, _candASL, _x, objNull, true, 1, "VIEW", "GEOM"]) isEqualTo []) exitWith {
                _seenByPlayer = true;
            };
        } forEach (_players select [0, 10]);
        if (_seenByPlayer) exitWith { [false, "spawn_in_player_los"] call _audit; };

        // Find clear road/ground spot
        private _spawnPos = _fromPos;
        if (_sKind == "civ_vehicle") then {
            private _rds = _fromPos nearRoads 120;
            if !(_rds isEqualTo []) then { _spawnPos = getPosATL (_rds select 0); };
        } else {
            _spawnPos = if (!isNil "MCO_OP_FindSafePos") then {
                [_fromPos, 0, 80, 6, 0.35] call MCO_OP_FindSafePos
            } else {
                [_fromPos, 0, 80, 6, 0, 0.35, 0] call BIS_fnc_findSafePos
            };
        };

        // Pick faction-authentic enemy classes from live mission units (never mismatched)
        private _eSide = east;
        private _ePool = ["O_G_Soldier_F", "O_G_Soldier_AR_F", "O_G_Soldier_SL_F"];
        private _missionEnemies = allUnits select { alive _x && { side group _x in [east, independent] } && { vehicle _x isEqualTo _x } };
        if !(_missionEnemies isEqualTo []) then {
            private _sample = selectRandom _missionEnemies;
            _eSide = side group _sample;
            private _sameFac = _missionEnemies select { faction _x == faction _sample };
            _ePool = (_sameFac apply { typeOf _x }) arrayIntersect (_sameFac apply { typeOf _x });
        };

        [_sKind, _spawnPos, _toPos, _eSide, _ePool, _regEntities] spawn {
            params ["_sKind", "_spawnPos", "_toPos", "_eSide", "_ePool", "_regEntities"];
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
                private _meta = missionNamespace getVariable ["MCO_CURATOR_Meta", createHashMap];
                _meta set ["ambientSpawns", (_meta getOrDefault ["ambientSpawns", 0]) + 1];
                MCO_CURATOR_Meta = _meta;
            };

            [_grp, false] call mco_curator_fnc_assignGid;
            [_objs, [_grp]] call _regEntities;

            _grp setBehaviour "AWARE";
            _grp setSpeedMode "LIMITED";
            private _wp = _grp addWaypoint [_toPos, 30];
            _wp setWaypointType "MOVE";
            _wp setWaypointBehaviour "AWARE";
            _wp setWaypointSpeed "LIMITED";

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

        [true, format ["ambient_spawned:%1", _sKind]] call _audit;
    };

    // 11. stand_down_group (deterministic combat-intensity cooldown -> AWARE + resume patrol/garrison)
    case "stand_down_group": {
        private _grp = [_cmd getOrDefault ["group_id", -1]] call _findGrp;
        private _duty = toUpperANSI (_cmd getOrDefault ["duty", "GARRISON"]);
        private _homePos = [_cmd getOrDefault ["home_pos", []]] call _toPos3;
        private _prot = [_grp] call _isProtected;
        if (_prot != "") exitWith { [false, _prot] call _audit; };

        // Live safety check: abort if group just re-engaged players
        private _players = (call BIS_fnc_listPlayers) select { alive _x && { side group _x == west } };
        private _maxKa = 0;
        {
            private _ka = _grp knowsAbout _x;
            if (_ka > _maxKa) then { _maxKa = _ka; };
        } forEach _players;
        if (_maxKa >= 1.5 && { CBA_missionTime <= ((_grp getVariable ["lambs_danger_contact", -999]) + 45) }) exitWith {
            [false, "still_in_contact"] call _audit;
        };

        private _ldr = leader _grp;
        if (_homePos isEqualTo []) then { _homePos = getPosATL _ldr; };

        _grp = [_grp, true, true] call lambs_wp_fnc_taskReset;
        [_grp, "AUTO"] call _unstickGrp;
        { _grp forgetTarget _x; } forEach _players;
        _grp setBehaviour "AWARE";
        _grp setCombatMode "YELLOW";
        _grp setSpeedMode "LIMITED";

        private _onFoot = (vehicle _ldr) isEqualTo _ldr;
        if (_duty == "PATROL") then {
            [_grp, _homePos, 150, 4, [], true] call lambs_wp_fnc_taskPatrol;
            _grp setBehaviour "AWARE";
            _grp setSpeedMode "LIMITED";
            { _x setWaypointBehaviour "AWARE"; _x setWaypointSpeed "LIMITED"; } forEach (waypoints _grp);
        } else {
            if (_duty == "GARRISON" && { _onFoot } && { count (nearestObjects [_homePos, ["House", "Building"], 90]) > 0 }) then {
                [_grp, _homePos, 85, [], false, false, -1, false] call lambs_wp_fnc_taskGarrison;
                _grp setBehaviour "AWARE";
            } else {
                private _wp1 = _grp addWaypoint [_homePos, 20];
                _wp1 setWaypointType "MOVE";
                _wp1 setWaypointBehaviour "AWARE";
                _wp1 setWaypointSpeed "LIMITED";
                private _wp2 = _grp addWaypoint [_homePos, 25];
                _wp2 setWaypointType "GUARD";
                _wp2 setWaypointBehaviour "AWARE";
            };
        };

        [true, format ["stand_down:%1", _duty]] call _audit;
    };

    default {
        [false, format ["unknown_action:%1", _kind]] call _audit;
    };
};
