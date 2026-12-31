import 'package:flutter/material.dart';

import '../../../records/data/repositories/lab_report_api_repository.dart';
import '../../../records/domain/entities/lab_report.dart';
import '../../data/repositories/abha_settings_store.dart';
import 'abha_p1_screen.dart';
import 'add_profile_screen.dart';

/// ABHA Settings screen styled after the reference PHR layout while keeping
/// live ABDM/Google Wallet integrations transparently marked as previews.
class AbhaSettingsScreen extends StatefulWidget {
  final String profileKey;
  final String name;
  final String? gender;
  final DateTime? dateOfBirth;
  final String? abhaNumber;
  final bool abhaVerified;
  final String? address;
  final PatientChoice? livePatient;
  final LabReportApiRepository? profilesRepository;
  final AbhaSettingsStore? settingsStore;
  final VoidCallback? onProfileUpdated;

  const AbhaSettingsScreen({
    super.key,
    required this.profileKey,
    required this.name,
    this.gender,
    this.dateOfBirth,
    this.abhaNumber,
    this.abhaVerified = false,
    this.address,
    this.livePatient,
    this.profilesRepository,
    this.settingsStore,
    this.onProfileUpdated,
  });

  @override
  State<AbhaSettingsScreen> createState() => _AbhaSettingsScreenState();
}

class _AbhaSettingsScreenState extends State<AbhaSettingsScreen> {
  late final _store = widget.settingsStore ?? AbhaSettingsStore();
  AbhaProfileSettings _settings = const AbhaProfileSettings();
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final loaded = await _store.load(widget.profileKey);
    if (!mounted) return;
    setState(() {
      _settings = loaded;
      _loading = false;
    });
  }

  Future<void> _update(AbhaProfileSettings next) async {
    setState(() => _settings = next);
    await _store.save(widget.profileKey, next);
  }

  void _showSnack(String message) {
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(message)));
  }

  int? _ageYears(DateTime? dob) {
    if (dob == null) return null;
    final now = DateTime.now();
    var age = now.year - dob.year;
    final hadBirthday =
        now.month > dob.month || (now.month == dob.month && now.day >= dob.day);
    if (!hadBirthday) age--;
    return age >= 0 ? age : null;
  }

  String _formatGender(String? raw) {
    if (raw == null || raw.trim().isEmpty) return 'Not provided';
    final clean = raw.trim().replaceAll('_', ' ');
    return '${clean[0].toUpperCase()}${clean.substring(1)}';
  }

  String _formatAbha(String? raw) {
    if (raw == null || raw.trim().isEmpty) return '';
    final digits = raw.replaceAll(RegExp(r'\D'), '');
    if (digits.length == 14) {
      return '${digits.substring(0, 2)}-${digits.substring(2, 6)}-'
          '${digits.substring(6, 10)}-${digits.substring(10, 14)}';
    }
    return raw.trim();
  }

  String _abhaAddress(String? raw) {
    if (raw == null || raw.trim().isEmpty) return '';
    final trimmed = raw.trim();
    if (trimmed.contains('@')) return trimmed;
    return '';
  }

  Future<void> _editDetails() async {
    final repo = widget.profilesRepository;
    final patient = widget.livePatient;
    if (repo == null || patient == null) {
      _showSnack('Sign in with the live backend to edit profile details.');
      return;
    }
    final edited = await Navigator.of(context).push<PatientChoice>(
      MaterialPageRoute(
        builder: (_) =>
            AddProfileScreen(repository: repo, existingProfile: patient),
      ),
    );
    if (!mounted || edited == null) return;
    widget.onProfileUpdated?.call();
    _showSnack('Profile details updated.');
  }

  void _showHealthLockerSheet() {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      builder: (sheetCtx) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(20, 0, 20, 24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                'ABHA Health Locker',
                style: theme.textTheme.titleMedium?.copyWith(
                  fontWeight: FontWeight.w800,
                ),
              ),
              const SizedBox(height: 10),
              Text(
                'Manage which hospitals, labs, and PHR apps can fetch or store records via ABDM Health Locker consent requests.',
                style: theme.textTheme.bodyMedium?.copyWith(
                  color: colors.onSurfaceVariant,
                ),
              ),
              const SizedBox(height: 14),
              Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: colors.secondary,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Row(
                  children: [
                    Icon(Icons.info_outline_rounded, color: colors.primary),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Text(
                        'Preview only · Live ABDM locker consents are not connected yet.',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: colors.onSurface,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 14),
              Align(
                alignment: Alignment.centerRight,
                child: TextButton(
                  onPressed: () => Navigator.of(sheetCtx).pop(),
                  child: const Text('Close'),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _confirmRemoveAbha() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dialogCtx) => AlertDialog(
        title: const Text('Remove ABHA profile?'),
        content: Text(
          'This disconnects the ABHA preview settings for ${widget.name} from Elder Care. '
          'Your Elder Care profile and uploaded lab reports will remain safe.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dialogCtx).pop(false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: Theme.of(context).colorScheme.error,
              foregroundColor: Theme.of(context).colorScheme.onError,
            ),
            onPressed: () => Navigator.of(dialogCtx).pop(true),
            child: const Text('Remove'),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    await _update(_settings.copyWith(disconnectedLocally: true));
    if (mounted) {
      _showSnack('ABHA preview settings disconnected for ${widget.name}.');
    }
  }

  Widget _sectionHeader(String title, {String? subtitle}) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Padding(
      padding: const EdgeInsets.only(top: 20, bottom: 8),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            title.toUpperCase(),
            style: theme.textTheme.labelMedium?.copyWith(
              color: colors.onSurfaceVariant,
              fontWeight: FontWeight.w800,
              letterSpacing: 0.7,
            ),
          ),
          if (subtitle != null) ...[
            const SizedBox(height: 4),
            Text(
              subtitle,
              style: theme.textTheme.bodySmall?.copyWith(
                color: colors.onSurfaceVariant,
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _card({required Widget child, EdgeInsetsGeometry? padding}) {
    final colors = Theme.of(context).colorScheme;
    return Material(
      color: colors.surface,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(16),
        side: BorderSide(color: colors.outlineVariant),
      ),
      clipBehavior: Clip.antiAlias,
      child: padding == null ? child : Padding(padding: padding, child: child),
    );
  }

  Widget _toggleTile({
    required String title,
    required bool value,
    required ValueChanged<bool> onChanged,
  }) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: _card(
        child: SwitchListTile(
          title: Text(
            title,
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w600,
            ),
          ),
          value: value,
          onChanged: _settings.disconnectedLocally ? null : onChanged,
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final age = _ageYears(widget.dateOfBirth);
    final genderLabel = _formatGender(widget.gender);
    final dobLabel = widget.dateOfBirth == null
        ? 'DOB not provided'
        : MaterialLocalizations.of(
            context,
          ).formatMediumDate(widget.dateOfBirth!);
    final formattedAbha = _settings.disconnectedLocally
        ? ''
        : _formatAbha(widget.abhaNumber);
    final abhaAddr = _settings.disconnectedLocally
        ? ''
        : _abhaAddress(widget.abhaNumber);
    final isLinked = formattedAbha.isNotEmpty;

    return Scaffold(
      appBar: AppBar(title: const Text('ABHA Settings'), centerTitle: true),
      body: SafeArea(
        child: _loading
            ? const Center(child: CircularProgressIndicator())
            : ListView(
                padding: const EdgeInsets.fromLTRB(18, 12, 18, 32),
                children: [
                  // Profile Summary Card
                  _card(
                    padding: const EdgeInsets.all(16),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.center,
                      children: [
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text.rich(
                                TextSpan(
                                  text: widget.name,
                                  style: theme.textTheme.titleMedium?.copyWith(
                                    fontWeight: FontWeight.w800,
                                  ),
                                  children: [
                                    TextSpan(
                                      text:
                                          ', $genderLabel${age == null ? '' : ', $age years'}',
                                      style: theme.textTheme.bodyMedium
                                          ?.copyWith(
                                            color: colors.onSurfaceVariant,
                                            fontWeight: FontWeight.w500,
                                          ),
                                    ),
                                  ],
                                ),
                              ),
                              const SizedBox(height: 6),
                              Row(
                                children: [
                                  Flexible(
                                    child: Text(
                                      isLinked
                                          ? 'ABHA No.: $formattedAbha'
                                          : 'ABHA No.: Not linked',
                                      style: theme.textTheme.bodyMedium
                                          ?.copyWith(
                                            color: isLinked
                                                ? colors.onSurface
                                                : colors.error,
                                            fontWeight: FontWeight.w600,
                                          ),
                                    ),
                                  ),
                                  if (isLinked && widget.abhaVerified) ...[
                                    const SizedBox(width: 6),
                                    const Icon(
                                      Icons.verified_rounded,
                                      size: 17,
                                      color: Color(0xFF12B76A),
                                    ),
                                  ],
                                ],
                              ),
                              if (abhaAddr.isNotEmpty) ...[
                                const SizedBox(height: 4),
                                Text(
                                  abhaAddr,
                                  style: theme.textTheme.bodySmall?.copyWith(
                                    color: colors.onSurfaceVariant,
                                  ),
                                ),
                              ],
                              if (_settings.disconnectedLocally) ...[
                                const SizedBox(height: 8),
                                TextButton.icon(
                                  style: TextButton.styleFrom(
                                    padding: EdgeInsets.zero,
                                    minimumSize: Size.zero,
                                    tapTargetSize:
                                        MaterialTapTargetSize.shrinkWrap,
                                  ),
                                  onPressed: () => _update(
                                    _settings.copyWith(
                                      disconnectedLocally: false,
                                    ),
                                  ),
                                  icon: const Icon(
                                    Icons.link_rounded,
                                    size: 16,
                                  ),
                                  label: const Text('Reconnect ABHA preview'),
                                ),
                              ],
                            ],
                          ),
                        ),
                        const SizedBox(width: 12),
                        Container(
                          width: 56,
                          height: 56,
                          decoration: BoxDecoration(
                            shape: BoxShape.circle,
                            color: colors.secondary,
                            border: Border.all(
                              color: const Color(0xFF12B76A),
                              width: 2,
                            ),
                          ),
                          child: Icon(
                            Icons.health_and_safety_rounded,
                            size: 28,
                            color: colors.primary,
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 16),

                  // Add to Google Wallet button (preview)
                  SizedBox(
                    height: 50,
                    child: FilledButton.icon(
                      style: FilledButton.styleFrom(
                        backgroundColor: const Color(0xFF1F1F1F),
                        foregroundColor: Colors.white,
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(14),
                        ),
                        textStyle: const TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      onPressed: () => _showSnack(
                        'Google Wallet pass requires live ABDM integration.',
                      ),
                      icon: const Icon(Icons.account_balance_wallet_rounded),
                      label: const Text('Add to Google Wallet'),
                    ),
                  ),
                  if (widget.livePatient != null &&
                      widget.profilesRepository != null &&
                      !widget.abhaVerified) ...[
                    const SizedBox(height: 10),
                    SizedBox(
                      height: 48,
                      child: OutlinedButton.icon(
                        style: OutlinedButton.styleFrom(
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(14),
                          ),
                        ),
                        onPressed: () async {
                          await Navigator.of(context).push<void>(
                            MaterialPageRoute(
                              builder: (_) => AbhaP1Screen(
                                patient: widget.livePatient!,
                                repository: widget.profilesRepository!,
                              ),
                            ),
                          );
                          if (mounted) widget.onProfileUpdated?.call();
                        },
                        icon: const Icon(Icons.verified_user_outlined),
                        label: const Text('Open ABHA Verification Preview (P1)'),
                      ),
                    ),
                  ],

                  // Personal Details
                  _sectionHeader('Personal details'),
                  _card(
                    padding: const EdgeInsets.all(16),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Expanded(
                              child: Text(
                                widget.name,
                                style: theme.textTheme.titleMedium?.copyWith(
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                            ),
                            TextButton(
                              onPressed: _editDetails,
                              child: const Text(
                                'Edit',
                                style: TextStyle(fontWeight: FontWeight.w700),
                              ),
                            ),
                          ],
                        ),
                        Text(
                          '$genderLabel · $dobLabel',
                          style: theme.textTheme.bodyMedium?.copyWith(
                            color: colors.onSurfaceVariant,
                          ),
                        ),
                        const SizedBox(height: 6),
                        Text(
                          widget.address?.trim().isNotEmpty == true
                              ? widget.address!
                              : 'Address syncs automatically when linked with ABDM.',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: colors.onSurfaceVariant,
                            height: 1.4,
                          ),
                        ),
                      ],
                    ),
                  ),

                  // Locker Permissions
                  _sectionHeader('Locker permissions'),
                  _card(
                    child: ListTile(
                      title: Text(
                        'ABHA Health Locker',
                        style: theme.textTheme.titleSmall?.copyWith(
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      trailing: const Icon(Icons.chevron_right_rounded),
                      onTap: _showHealthLockerSheet,
                    ),
                  ),

                  // Link Records Automatically
                  _sectionHeader(
                    'Link records automatically',
                    subtitle:
                        'Allow Elder Care PHR app to link records from different sources with your ABHA',
                  ),
                  _toggleTile(
                    title: 'Gmail Records',
                    value: _settings.gmailRecords,
                    onChanged: (v) =>
                        _update(_settings.copyWith(gmailRecords: v)),
                  ),
                  _toggleTile(
                    title: 'Self Assessment',
                    value: _settings.selfAssessment,
                    onChanged: (v) =>
                        _update(_settings.copyWith(selfAssessment: v)),
                  ),

                  // Link Body Vitals Automatically
                  _sectionHeader(
                    'Link body vitals automatically',
                    subtitle:
                        'Allow Elder Care PHR app to link different body vitals with your ABHA',
                  ),
                  _toggleTile(
                    title: 'Heart Rate',
                    value: _settings.heartRate,
                    onChanged: (v) => _update(_settings.copyWith(heartRate: v)),
                  ),
                  _toggleTile(
                    title: 'Step Count',
                    value: _settings.stepCount,
                    onChanged: (v) => _update(_settings.copyWith(stepCount: v)),
                  ),
                  _toggleTile(
                    title: 'Body Mass Index',
                    value: _settings.bmi,
                    onChanged: (v) => _update(_settings.copyWith(bmi: v)),
                  ),

                  const SizedBox(height: 10),
                  // Remove ABHA profile from Elder Care
                  _card(
                    child: ListTile(
                      title: Text(
                        'Remove ABHA profile from Elder Care',
                        style: theme.textTheme.titleSmall?.copyWith(
                          color: colors.error,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      trailing: Icon(
                        Icons.chevron_right_rounded,
                        color: colors.error,
                      ),
                      onTap: _settings.disconnectedLocally
                          ? null
                          : _confirmRemoveAbha,
                    ),
                  ),
                  const SizedBox(height: 14),
                  Text(
                    'Preferences saved locally · Live ABDM sync is not connected yet.',
                    textAlign: TextAlign.center,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: colors.onSurfaceVariant,
                    ),
                  ),
                ],
              ),
      ),
    );
  }
}
