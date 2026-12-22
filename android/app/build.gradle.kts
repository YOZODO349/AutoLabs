import java.util.Properties

plugins {
    id("com.android.application")
}

android {
    namespace = "com.gamepilot.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.gamepilot.app"
        minSdk = 30            // 无线调试（Shizuku 不用电脑启动）要 Android 11
        targetSdk = 35
        versionCode = 14
        versionName = "0.1.12"
        ndk { abiFilters += "arm64-v8a" }
    }
    buildFeatures { buildConfig = true }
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

dependencies {
    implementation("dev.rikka.shizuku:api:13.1.5")
    implementation("dev.rikka.shizuku:provider:13.1.5")
}
