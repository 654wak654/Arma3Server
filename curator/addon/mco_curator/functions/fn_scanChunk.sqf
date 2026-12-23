params ["_step", "_arg"];
if (!isServer) exitWith {};

switch (_step) do {
    case "meta": {
        private _meta = missionNamespace getVariable ["MCO_CURATOR_Meta", createHashMap];
        private _opState = missionNamespace getVariable ["MCO_OP_State", createHashMap];
        private _opName = if (_opState isEqualType createHashMap) then { _opState getOrDefault ["opName", missionName] } else { missionName };

        // Markers (NAI circles, objectives, base respawn, player tactical markers)
        private _mkrs = [];
        {
            private _sm = [_x, -1, "", true] call MCO_CURATOR_SerializeMarker;
            if (!isNil "_sm") then { _mkrs pushBack _sm; };
        } forEach allMapMarkers;

        // Tasks
        private _players = call BIS_fnc_listPlayers;
        private _tIds = missionNamespace getVariable ["MCO_OP_Tasks", []];
        if (_tIds isEqualTo [] && { count _players > 0 }) then {
            _tIds = (_players select 0) call BIS_fnc_tasksUnit;
        };
        private _tasks = [];
        if (!_arg) then { MCO_CURATOR_TaskStates = createHashMap; };
        {
            private _st = _x call BIS_fnc_taskState;
            if (_st != "") then { MCO_CURATOR_TaskStates set [_x, _st]; };
            private _desc = _x call BIS_fnc_taskDescription;
            private _dest = _x call BIS_fnc_taskDestination;
            private _tDescRaw = _desc param [0, ""];
            private _tTitleRaw = _desc param [1, ""];
            private _tDesc = if (_tDescRaw isEqualType []) then { _tDescRaw param [0, ""] } else { _tDescRaw };
            private _tTitle = if (_tTitleRaw isEqualType []) then { _tTitleRaw param [0, ""] } else { _tTitleRaw };
            private _dp = if (_dest isEqualType [] && { count _dest >= 2 }) then { [round (_dest select 0), round (_dest select 1)] } else { [] };
            _tasks pushBack [_x, _st, _tTitle, _tDesc, _dp];
        } forEach _tIds;

        private _basePos = getMarkerPos "respawn_west";
        if (_basePos isEqualTo [0, 0, 0]) then {
            private _rwMkrs = allMapMarkers select { (toLowerANSI _x) find "respawn_west" == 0 };
            if !(_rwMkrs isEqualTo []) then {
                _basePos = getMarkerPos (_rwMkrs select 0);
            };
        };
        if (_arg && { _basePos isEqualTo [0, 0, 0] }) then {
            private _savedBase = _meta getOrDefault ["basePos", []];
            if (_savedBase isEqualType [] && { count _savedBase >= 2 } && { !(_savedBase isEqualTo [0, 0, 0]) }) then {
                _basePos = _savedBase;
            };
        };
        if (_basePos isEqualTo [0, 0, 0] && { count _players > 0 }) then {
            _basePos = getPosASL (_players select 0);
        };
        if (!_arg && { !(_basePos isEqualTo [0, 0, 0]) }) then {
            _meta set ["basePos", _basePos];
            MCO_CURATOR_Meta = _meta;
        };

        private _classNames = createHashMap;
        if (!isNil "MCO_CURATOR_NoteClassName") then {
            {
                if (!isNull _x && { alive _x } && { _x isKindOf "AllVehicles" }) then {
                    [typeOf _x, "CfgVehicles"] call MCO_CURATOR_NoteClassName;
                    {
                        if ([_x] call MCO_CURATOR_IsLethalWeapon) then {
                            [_x, "CfgWeapons"] call MCO_CURATOR_NoteClassName;
                        };
                    } forEach (_x weaponsTurret [0]);
                };
            } forEach vehicles;
            {
                if (!isNull _x && { alive _x }) then {
                    {
                        if ([_x] call MCO_CURATOR_IsLethalWeapon) then {
                            [_x, "CfgWeapons"] call MCO_CURATOR_NoteClassName;
                        };
                    } forEach [primaryWeapon _x, secondaryWeapon _x, handgunWeapon _x];
                };
            } forEach allUnits;
            {
                MCO_CURATOR_SentClassNames set [_x, _y];
            } forEach MCO_CURATOR_PendingClassNames;
            MCO_CURATOR_PendingClassNames = createHashMap;
            {
                _classNames set [_x, _y];
            } forEach MCO_CURATOR_SentClassNames;
        };

        private _enemySides = if (!isNil "MCO_CURATOR_EnemySides") then { call MCO_CURATOR_EnemySides } else { [east, independent] };
        private _pkt = createHashMapFromArray [
            ["k", "scan_meta"],
            ["t", CBA_missionTime],
            ["resync", _arg],
            ["world", worldName],
            ["worldSize", worldSize],
            ["mission", missionName],
            ["opName", _opName],
            ["run_id", missionNamespace getVariable ["MCO_OP_RunId", -1]],
            ["has_mco_op", !isNil "MCO_OP_RunId" && { (missionNamespace getVariable ["MCO_OP_RunId", 0]) > 0 }],
            ["enemy_sides", _enemySides apply { str _x }],
            ["base_pos", [round (_basePos select 0), round (_basePos select 1)]],
            ["date", date],
            ["sun", round (sunOrMoon * 100) / 100],
            ["lambs_radio_disabled", missionNamespace getVariable ["lambs_main_radioDisabled", false]],
            ["lambs_share_range", missionNamespace getVariable ["lambs_main_combatShareRange", 60]],
            ["lambs_radio_shout", missionNamespace getVariable ["lambs_main_radioShout", 60]],
            ["meta", _meta],
            ["class_names", _classNames],
            ["markers", _mkrs],
            ["tasks", _tasks]
        ];
        if (!isNil "MCO_CURATOR_SliceADefaults" && { !isNil "MCO_CURATOR_SliceBDefaults" }) then {
            _pkt set ["defaults", createHashMapFromArray [
                ["slice_a", MCO_CURATOR_SliceADefaults],
                ["slice_b", MCO_CURATOR_SliceBDefaults]
            ]];
        };
        [_pkt] call mco_curator_fnc_sendPacket;
    };

    case "groups": {
        // _arg = array of up to 5 groups
        private _west = (call BIS_fnc_listPlayers) select { alive _x && { side group _x == west } };
        private _out = [];
        {
            private _row = [_x, true, _west, true] call mco_curator_fnc_serializeGroup;
            if (!isNil "_row") then { _out pushBack _row; };
        } forEach _arg;

        if !(_out isEqualTo []) then {
            [createHashMapFromArray [
                ["k", "scan_groups"],
                ["t", CBA_missionTime],
                ["g", _out]
            ]] call mco_curator_fnc_sendPacket;
        };
    };

    case "assets": {
        // _arg = array of up to 25 vehicles/objects
        private _out = [];
        {
            if (isNull _x || {!alive _x}) then { continue };
            private _p = getPosASL _x;
            _out pushBack [
                typeOf _x,
                [round (_p select 0), round (_p select 1), round (_p select 2)],
                count (crew _x),
                locked _x,
                round ((damage _x) * 100) / 100,
                netId _x
            ];
        } forEach _arg;

        if !(_out isEqualTo []) then {
            [createHashMapFromArray [
                ["k", "scan_assets"],
                ["t", CBA_missionTime],
                ["a", _out]
            ]] call mco_curator_fnc_sendPacket;
        };
    };

    case "los": {
        // _arg = [_reqId, _kind, [[_pairId, _posA, _posB], ...]] (<= 30 pairs per frame)
        _arg params ["_reqId", "_kind", "_pairs"];
        private _res = [];
        {
            _x params ["_pid", "_pa", "_pb"];
            private _clear = !(terrainIntersectASL [_pa, _pb]);
            _res pushBack [_pid, _clear];
        } forEach _pairs;
        [createHashMapFromArray [
            ["k", "los_result"],
            ["t", CBA_missionTime],
            ["req_id", _reqId],
            ["kind", _kind],
            ["r", _res]
        ]] call mco_curator_fnc_sendPacket;
    };

    case "done": {
        [createHashMapFromArray [
            ["k", "scan_done"],
            ["t", CBA_missionTime],
            ["resync", _arg]
        ]] call mco_curator_fnc_sendPacket;
    };
};
