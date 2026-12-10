plugins {
    id("com.android.application") // Kotlin is built into the Android plugin
}

android {
    namespace = "net.panopticon.link"
    compileSdk = 36
    defaultConfig {
        applicationId = "net.panopticon.link"
        minSdk = 29 // Samsung Health needs Android 10
        targetSdk = 36
        versionCode = 7
        versionName = "0.7"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation("androidx.work:work-runtime-ktx:2.11.2")
    // Samsung Health Data SDK: download it from developer.samsung.com into app/libs (not kept in the repository)
    implementation(files("libs/samsung-health-data-api-1.1.0.aar"))
    implementation("com.google.code.gson:gson:2.13.2") // used by the SDK
    implementation("org.jetbrains.kotlin:kotlin-parcelize-runtime:2.2.10") // likewise
}
