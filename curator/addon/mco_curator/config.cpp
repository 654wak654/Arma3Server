class CfgPatches {
    class mco_curator {
        name = "[MCo] AI Curator";
        author = "MCo";
        authors[] = {"MCo"};
        url = "https://mcore.xyz/";
        requiredAddons[] = {"A3_Data_F", "cba_main"};
        requiredVersion = 2.18;
        units[] = {};
        weapons[] = {};
    };
};

class CfgFunctions {
    class mco_curator {
        class main {
            file = "mco_curator\functions";
            class init {
                postInit = 1;
            };
            class assignGid {};
            class enqueueEvent {};
            class sendPacket {};
            class scanChunk {};
            class serializeGroup {};
            class sliceA {};
            class sliceB {};
            class sliceC {};
            class handleCommand {};
            class executeAction {};
        };
    };

    class mco {
        class fetch {
            file = "mco_curator\functions";
            class fetchInit {
                postInit = 1;
            };
            class fetchScript {};
            class fetchDrain {};
        };
    };
};
