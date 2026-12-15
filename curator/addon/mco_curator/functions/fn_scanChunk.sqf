params ["_step", "_arg"];
if (!isServer) exitWith {};

switch (_step) do {
    case "meta": {
        private _meta = missionNamespace getVariable ["MCO_CURATOR_Meta", createHashMap];
        private _opState = missionNamespace getVariable ["MCO_OP_State", createHashMap];
        private _opName = if (_opState isEqualType createHashMap) then { _opState getOrDefault ["opName", missionName] } else { missionName };

        // Markers (NAI circles, objectives, base respawn)
        private _mkrs = [];
        {
            private _mp = getMarkerPos _x;
            private _ms = getMarkerSize _x;
            _mkrs pushBack [
                _x,
                markerShape _x,
                markerType _x,
                markerBrush _x,
                markerColor _x,
                markerText _x,
                [round (_mp select 0), round (_mp select 1)],
                [round (_ms select 0), round (_ms select 1)]
            ];
        } forEach allMapMarkers;

        // Tasks
        private _players = call BIS_fnc_listPlayers;
        private _tIds = missionNamespace getVariable ["MCO_OP_Tasks", []];
        if (_tIds isEqualTo [] && { count _players > 0 }) then {
            _tIds = (_players select 0) call BIS_fnc_tasksUnit;
        };
        private _tasks = [];
        {
            private _desc = _x call BIS_fnc_taskDescription;
            private _dest = _x call BIS_fnc_taskDestination;
            private _dp = if (_dest isEqualType [] && { count _dest >= 2 }) then { [round (_dest select 0), round (_dest select 1)] } else { [] };
            _tasks pushBack [_x, _x call BIS_fnc_taskState, _desc param [1, ""], _desc param [0, ""], _dp];
        } forEach _tIds;

        private _basePos = getMarkerPos "respawn_west";
        if (_basePos isEqualTo [0, 0, 0] && { count _players > 0 }) then {
            _basePos = getPosASL (_players select 0);
        };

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
            ["base_pos", [round (_basePos select 0), round (_basePos select 1)]],
            ["date", date],
            ["sun", round (sunOrMoon * 100) / 100],
            ["lambs_radio_disabled", missionNamespace getVariable ["lambs_main_radioDisabled", false]],
            ["lambs_share_range", missionNamespace getVariable ["lambs_main_combatShareRange", 60]],
            ["lambs_radio_shout", missionNamespace getVariable ["lambs_main_radioShout", 60]],
            ["meta", _meta],
            ["markers", _mkrs],
            ["tasks", _tasks]
        ];
        [_pkt] call mco_curator_fnc_sendPacket;
    };

    case "groups": {
        // _arg = array of up to 5 groups
        private _out = [];
        {
            if (isNull _x) then { continue };
            private _sd = side _x;
            if !(_sd in [east, independent, civilian]) then { continue };
            private _alive = (units _x) select { alive _x };
            if (_alive isEqualTo []) then { continue };
            private _gid = [_x, true] call mco_curator_fnc_assignGid;
            if (_gid < 0) then { continue };
            private _ldr = leader _x;
            private _pos = getPosASL _ldr;
            private _v = vehicle _ldr;
            private _inVeh = _v isNotEqualTo _ldr;
            private _isGarrison =
                (_x getVariable ["lambs_main_currentTactic", ""] == "taskGarrison")
                || { count (_ldr getVariable ["lambs_wp_eventhandlers", []]) > 0 };
            private _locked =
                (_x getVariable ["mco_curator_locked", false])
                || { _x getVariable ["lambs_danger_disableGroupAI", false] }
                || { !(_ldr checkAIFeature "PATH") && { !_isGarrison } };
            private _eff = _alive select {
                !(_x getVariable ["ACE_isUnconscious", false])
                && { !(_x getVariable ["ace_captives_isHandcuffed", false]) }
            };
            private _hasLrPack = ({
                (_x getVariable ["lambs_danger_dangerRadio", false])
                || { "b_radiobag_01_" in (toLowerANSI (backpack _x)) }
                || { getNumber (configFile >> "CfgVehicles" >> backpack _x >> "tf_hasLRradio") == 1 }
            } count _eff) > 0;
            private _hasSrRadio = ({
                (((assignedItems _x) + (items _x)) findIf { _x isKindOf ["ItemRadio", configFile >> "CfgWeapons"] }) >= 0
            } count _eff) > 0;
            private _hasVehRadio = _inVeh && { !isNil "TFAR_fnc_hasVehicleRadio" } && { _v call TFAR_fnc_hasVehicleRadio };
            private _hasNvg = ({ (hmd _x) != "" } count _alive) > 0;
            private _fac = faction _ldr;
            private _coefNs = missionNamespace getVariable ["mco_factionCoefNamespace", objNull];
            private _fCoef = if (!isNull _coefNs) then { _coefNs getVariable [_fac, 1.0] } else { 1.0 };

            _out pushBack (createHashMapFromArray [
                ["gid", _gid],
                ["sd", str _sd],
                ["fac", _fac],
                ["fcoef", _fCoef],
                ["n", count _alive],
                ["p", [round (_pos select 0), round (_pos select 1), round (_pos select 2)]],
                ["lk", _locked],
                ["vc", if (_inVeh) then { typeOf _v } else { "" }],
                ["lrp", _hasLrPack],
                ["srr", _hasSrRadio],
                ["vr", _hasVehRadio],
                ["nvg", _hasNvg],
                ["ldr", typeOf _ldr],
                ["lt", _x getVariable ["lambs_main_currentTactic", ""]],
                ["wp", count (waypoints _x)]
            ]);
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
                round ((damage _x) * 100) / 100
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
