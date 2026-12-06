#!/usr/bin/env node
"use strict";
process.argv = [process.argv[0], process.argv[1], "--auto", "--action", "preflight"];
require("../index.js");
