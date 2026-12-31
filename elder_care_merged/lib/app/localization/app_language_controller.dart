import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Represents an app language option (English + all 22 scheduled Indian languages).
class AppLanguageOption {
  final String code;
  final String nativeName;
  final String englishName;

  const AppLanguageOption({
    required this.code,
    required this.nativeName,
    required this.englishName,
  });
}

const List<AppLanguageOption> kIndianLanguageOptions = [
  AppLanguageOption(code: 'en', nativeName: 'English', englishName: 'English'),
  AppLanguageOption(code: 'hi', nativeName: 'हिन्दी', englishName: 'Hindi'),
  AppLanguageOption(code: 'as', nativeName: 'অসমীয়া', englishName: 'Assamese'),
  AppLanguageOption(code: 'bn', nativeName: 'বাংলা', englishName: 'Bengali'),
  AppLanguageOption(code: 'brx', nativeName: 'बड़ो', englishName: 'Bodo'),
  AppLanguageOption(code: 'doi', nativeName: 'डोगरी', englishName: 'Dogri'),
  AppLanguageOption(code: 'gu', nativeName: 'ગુજરાતી', englishName: 'Gujarati'),
  AppLanguageOption(code: 'kn', nativeName: 'ಕನ್ನಡ', englishName: 'Kannada'),
  AppLanguageOption(
    code: 'ks',
    nativeName: 'کٲشُر / कॉशुर',
    englishName: 'Kashmiri',
  ),
  AppLanguageOption(code: 'kok', nativeName: 'कोंकणी', englishName: 'Konkani'),
  AppLanguageOption(code: 'mai', nativeName: 'मैथिली', englishName: 'Maithili'),
  AppLanguageOption(code: 'ml', nativeName: 'മലയാളം', englishName: 'Malayalam'),
  AppLanguageOption(
    code: 'mni',
    nativeName: 'মৈতৈলোন্',
    englishName: 'Manipuri (Meitei)',
  ),
  AppLanguageOption(code: 'mr', nativeName: 'मराठी', englishName: 'Marathi'),
  AppLanguageOption(code: 'ne', nativeName: 'नेपाली', englishName: 'Nepali'),
  AppLanguageOption(code: 'or', nativeName: 'ଓଡ଼ିଆ', englishName: 'Odia'),
  AppLanguageOption(code: 'pa', nativeName: 'ਪੰਜਾਬੀ', englishName: 'Punjabi'),
  AppLanguageOption(code: 'sa', nativeName: 'संस्कृतम्', englishName: 'Sanskrit'),
  AppLanguageOption(code: 'sat', nativeName: 'ᱥᱟᱱᱛᱟᱲᱤ', englishName: 'Santali'),
  AppLanguageOption(
    code: 'sd',
    nativeName: 'सिंधी / سنڌي',
    englishName: 'Sindhi',
  ),
  AppLanguageOption(code: 'ta', nativeName: 'தமிழ்', englishName: 'Tamil'),
  AppLanguageOption(code: 'te', nativeName: 'తెలుగు', englishName: 'Telugu'),
  AppLanguageOption(code: 'ur', nativeName: 'اردو', englishName: 'Urdu'),
];

abstract interface class LanguagePreferenceStore {
  Future<String?> read();
  Future<void> write(String value);
}

class DeviceLanguagePreferences implements LanguagePreferenceStore {
  late final _preferences = SharedPreferencesAsync();
  @override
  Future<String?> read() => _preferences.getString('eldercare_language_code');
  @override
  Future<void> write(String value) =>
      _preferences.setString('eldercare_language_code', value);
}

/// Persists the user's selected Indian language preference across sessions.
class AppLanguageController extends ChangeNotifier {
  final LanguagePreferenceStore _store;
  String _code;
  bool _disposed = false;

  AppLanguageController({
    String initialCode = 'en',
    LanguagePreferenceStore? store,
  }) : _code = initialCode,
       _store = store ?? DeviceLanguagePreferences();

  String get code => _code;

  AppLanguageOption get selected =>
      kIndianLanguageOptions.where((l) => l.code == _code).firstOrNull ??
      kIndianLanguageOptions.first;

  Future<void> load() async {
    try {
      final saved = await _store.read();
      if (_disposed || saved == null) return;
      if (kIndianLanguageOptions.any((l) => l.code == saved)) {
        _code = saved;
        notifyListeners();
      }
    } catch (_) {
      // Keep default language when preferences cannot be read.
    }
  }

  Future<void> setLanguage(String code) async {
    if (!kIndianLanguageOptions.any((l) => l.code == code)) return;
    _code = code;
    notifyListeners();
    try {
      await _store.write(code);
    } catch (_) {
      // Selection stays active for the current session.
    }
  }

  @override
  void dispose() {
    _disposed = true;
    super.dispose();
  }
}
