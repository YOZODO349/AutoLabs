import java.util.Properties
import java.util.zip.GZIPInputStream

plugins {
    id("com.android.application")
}

// The interpreter is launched by the local shell, not System.loadLibrary().
// ndk.abiFilters alone cannot choose the runtime inside an asset.
val engineAbi = providers.gradleProperty("autoLabsAbi").orElse("arm64-v8a").get()
require(engineAbi in setOf("arm64-v8a", "x86_64")) { "Unsupported engine ABI: $engineAbi" }
val runtimeFile = if (engineAbi == "x86_64") rootProject.file("runtime/gp-runtime-x86_64.tar.gz")
                  else file("src/main/assets/runtime.tar.gz")
val engineAssets = layout.buildDirectory.dir("engine-assets/$engineAbi")
val prepareEngineAssets = tasks.register<Sync>("prepareEngineAssets") {
    inputs.property("engineAbi", engineAbi)
    inputs.file(runtimeFile)
    from("src/main/assets") { exclude("runtime.tar.gz") }
    from(runtimeFile) { rename { "runtime.tar.gz" } }
    into(engineAssets)
    doFirst {
        // pack_runtime.py writes Python first, optionally preceded by a PAX header.
        val buf = GZIPInputStream(runtimeFile.inputStream()).use { it.readNBytes(65536) }
        val name = "usr/bin/python3\u0000".toByteArray()
        val header = (0..(buf.size - 532) step 512).firstOrNull { i ->
            name.indices.all { j -> buf[i+j] == name[j] }
        } ?: error("Runtime must start with usr/bin/python3")
        val pos = header + 512
        require(buf.copyOfRange(pos, pos+6).contentEquals(byteArrayOf(127,69,76,70,2,1))
                && (buf[pos+18].toInt() and 255) == (if (engineAbi == "x86_64") 62 else 183)
                && buf[pos+19].toInt() == 0) { "Wrong Python executable for $engineAbi" }
    }
    doLast { engineAssets.get().file("engine-abi.txt").asFile.writeText(engineAbi) }
}

android {
    namespace = "com.gamepilot.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.gamepilot.app"
        minSdk = 30            // 无线调试（Shizuku 不用电脑启动）要 Android 11
        targetSdk = 35
        versionCode = 18
        versionName = "0.1.16"
        ndk { abiFilters += engineAbi }
        buildConfigField("String", "ENGINE_ABI", "\"$engineAbi\"")
    }
    sourceSets.getByName("main").assets.setSrcDirs(listOf(engineAssets))
    buildFeatures { buildConfig = true }
    testOptions { unitTests.isIncludeAndroidResources = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    androidResources {
        // 构建工具会把 .tar.gz 资源解成 .tar 再按 zip 压缩放进 APK（手机上的名字是 assets/runtime.tar、assets/app.tar）
    }
    // 正式签名（2026-12-09 开源准备）：android/keystore.properties（不进仓库）里写 storeFile / storePassword / keyAlias / keyPassword。
    // 没有这个文件时 release 退回 debug 签名，只能自己装着试，不能发布（换签名后玩家要卸载重装）。
    val keystoreFile = rootProject.file("keystore.properties")
    val keystore = Properties().apply { if (keystoreFile.exists()) keystoreFile.inputStream().use { load(it) } }
    signingConfigs {
        if (keystoreFile.exists()) create("release") {
            storeFile = rootProject.file(keystore.getProperty("storeFile"))
            storePassword = keystore.getProperty("storePassword")
            keyAlias = keystore.getProperty("keyAlias")
            keyPassword = keystore.getProperty("keyPassword")
        }
    }
    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName(if (keystoreFile.exists()) "release" else "debug")
        }
    }
}

tasks.named("preBuild") { dependsOn(prepareEngineAssets) }

dependencies {
    implementation("dev.rikka.shizuku:api:13.1.5")
    implementation("dev.rikka.shizuku:provider:13.1.5")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.14.1")
}
