setTimeout(function () {
    var base = Module.findBaseAddress("libil2cpp.so");
    console.log("[CHECK] libil2cpp.so base = " + base);
    if (!base) {
        console.log("[CHECK] modules:");
        Process.enumerateModules().forEach(function (m) { console.log("  " + m.name); });
    }
}, 12000);