params [["_payload", createHashMap]];
if (!isServer) exitWith {};
private _json = if (_payload isEqualType "") then { _payload } else { toJSON _payload };
if (missionNamespace getVariable ["MCO_CURATOR_MOCK_CAPTURE", false]) exitWith {
    MCO_CURATOR_MOCK_OUTBOX pushBack _json;
};
"mco_curator" callExtension ["send", [_json]];
