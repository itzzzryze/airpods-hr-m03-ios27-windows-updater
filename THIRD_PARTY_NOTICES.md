# Third-party notices

This distribution includes independently authored Python transport/launcher code, Java desktop adapter source and compiled glue classes, documentation, tests, and integrity manifests. It does not contain the upstream APK, vendor firmware, decompiled SDK classes, dex2jar or Java runtime binaries. Preparation retrieves third-party files locally from pinned upstream sources, subject to their availability and terms.

| Component | Source | Use / rights |
| --- | --- | --- |
| M03 patch and Android APK (v0.1.0) | [NoRiCKaB3/hr-m03-st-ios27-patch](https://github.com/NoRiCKaB3/hr-m03-st-ios27-patch) | Upstream source for the optional image and existing vendor update engine. No license grant is claimed for its embedded vendor code or firmware. |
| Original HR+ patch | [Niaktou/hrplus-ios27-patch](https://github.com/Niaktou/hrplus-ios27-patch) | Original negotiation compatibility research; no HR+ image is used. |
| dex2jar 2.4 | [pxb1988/dex2jar](https://github.com/pxb1988/dex2jar) | Apache License 2.0 per upstream. Retain the notices in the locally extracted distribution. |
| Eclipse Temurin/OpenJDK JRE | [adoptium/temurin21-binaries](https://github.com/adoptium/temurin21-binaries) | Locally downloaded runtime; retain upstream legal notices and applicable licenses. |
| Stock HR M03-ST V012 | Vendor update service documented by the upstream M03 project | Pinned file hash; firmware ownership and applicable terms remain with the rights holder. |

The compatible Java package/class names in `java-src/` are used to connect to the existing SDK interfaces. The included JAR is the independent adapter, not the vendor FOTA implementation. The SDK fingerprints in `sdk_reference.json` contain class names, sizes and hashes, not class bytecode. The MIT license in this repository applies only to the independently authored project files and does not relicense third-party material.
