import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'abha_sandbox.dart';

import '../../../records/data/repositories/lab_report_api_repository.dart';
import '../../../records/domain/entities/lab_report.dart';

class AbhaP1Screen extends StatefulWidget {
  final PatientChoice patient;
  final LabReportApiRepository repository;

  const AbhaP1Screen({
    super.key,
    required this.patient,
    required this.repository,
  });

  @override
  State<AbhaP1Screen> createState() => _AbhaP1ScreenState();
}

class _AbhaP1ScreenState extends State<AbhaP1Screen> {
  final _otp = TextEditingController();
  bool _busy = true;
  bool _available = false;
  bool _sandbox = false;
  Map<String, dynamic>? _completed;
  String _journey = 'link';
  String _method = 'abha_number';
  bool _consent = false;
  String? _challenge;
  String? _previewOtp;
  List<String> _addresses = [];
  String? _address;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _otp.dispose();
    super.dispose();
  }

  Future<void> _run(Future<void> Function() action) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await action();
    } catch (error) {
      if (mounted) setState(() => _error = labErrorMessage(error));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _load() => _run(() async {
    final data = await widget.repository.abhaP1Request(widget.patient.id);
    if (!mounted) return;
    setState(() {
      _available = data['preview_available'] == true;
      _sandbox = data['sandbox_available'] == true;
      if (_sandbox) data['preview'] = data['sandbox'];
      _completed = data['preview'] is Map<String, dynamic>
          ? data['preview'] as Map<String, dynamic>
          : null;
    });
  });

  Future<void> _start() => _run(() async {
    final data = await widget.repository.abhaP1Request(
      widget.patient.id,
      action: 'start',
      body: {'journey': _journey, 'method': _method, 'consent': _consent},
    );
    if (!mounted) return;
    setState(() {
      _challenge = data['challenge_id'] as String;
      _previewOtp = data['preview_otp'] as String;
      _otp.clear();
    });
  });

  Future<void> _verify() => _run(() async {
    final data = await widget.repository.abhaP1Request(
      widget.patient.id,
      action: 'verify',
      body: {'challenge_id': _challenge, 'otp': _otp.text.trim()},
    );
    if (!mounted) return;
    setState(() {
      _addresses = List<String>.from(data['addresses'] as List);
      _address = null;
      _otp.clear();
      _previewOtp = null;
    });
  });

  Future<void> _complete() => _run(() async {
    final data = await widget.repository.abhaP1Request(
      widget.patient.id,
      action: 'complete',
      body: {'challenge_id': _challenge, 'address': _address},
    );
    if (!mounted) return;
    setState(() {
      _completed = data;
      _clearChallenge();
    });
  });

  void _clearChallenge() {
    _challenge = null;
    _previewOtp = null;
    _addresses = [];
    _address = null;
    _otp.clear();
    _consent = false;
  }

  Future<void> _reset() => _run(() async {
    await widget.repository.abhaP1Request(widget.patient.id, reset: true);
    if (!mounted) return;
    setState(() {
      _completed = null;
      _clearChallenge();
    });
  });

  @override
  Widget build(BuildContext context) {
    if (_sandbox) {
      return AbhaSandbox(
        patient: widget.patient,
        repository: widget.repository,
        initial: _completed,
      );
    }
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Scaffold(
      appBar: AppBar(title: const Text('ABHA registration & linking')),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(20),
          children: [
            Text(widget.patient.name, style: theme.textTheme.headlineSmall),
            Text(widget.patient.relationship.replaceAll('_', ' ')),
            const SizedBox(height: 16),
            Card(
              color: colors.secondaryContainer,
              child: const Padding(
                padding: EdgeInsets.all(16),
                child: Text(
                  'This is a local test journey '
                  'with fictional identities. No OTP is sent, no real ABHA is created '
                  'or linked, and no health records are shared.',
                ),
              ),
            ),
            if (_busy) const LinearProgressIndicator(),
            if (_error != null) ...[
              const SizedBox(height: 12),
              Text(_error!, style: TextStyle(color: colors.error)),
              if (!_available)
                TextButton(
                  onPressed: _busy ? null : _load,
                  child: const Text('Retry'),
                ),
            ],
            if (_available) ...[
              const SizedBox(height: 20),
              if (_completed != null) ...[
                Icon(
                  Icons.check_circle_outline,
                  size: 44,
                  color: colors.primary,
                ),
                Text(
                  'Preview completed',
                  textAlign: TextAlign.center,
                  style: theme.textTheme.titleLarge,
                ),
                const SizedBox(height: 12),
                Text('Fictional address: ${_completed!['address']}'),
                const Text('Real ABHA verification: pending'),
                const SizedBox(height: 16),
                OutlinedButton(
                  onPressed: _busy ? null : _reset,
                  child: const Text('Clear preview'),
                ),
              ] else if (_addresses.isNotEmpty) ...[
                Text(
                  _journey == 'register'
                      ? 'Choose a fictional ABHA address'
                      : 'Select a fictional linked address',
                  style: theme.textTheme.titleLarge,
                ),
                for (final address in _addresses)
                  ListTile(
                    title: Text(address),
                    leading: Icon(
                      _address == address
                          ? Icons.radio_button_checked
                          : Icons.radio_button_unchecked,
                    ),
                    onTap: _busy
                        ? null
                        : () => setState(() => _address = address),
                  ),
                FilledButton(
                  onPressed: _busy || _address == null ? null : _complete,
                  child: const Text('Complete local preview'),
                ),
                TextButton(
                  onPressed: _busy ? null : _reset,
                  child: const Text('Start over'),
                ),
              ] else if (_challenge != null) ...[
                Text('Enter the test OTP', style: theme.textTheme.titleLarge),
                const SizedBox(height: 12),
                Text('Local preview code: ${_previewOtp ?? ''}'),
                const Text(
                  'This code is generated locally and expires after five minutes.',
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: _otp,
                  keyboardType: TextInputType.number,
                  inputFormatters: [
                    FilteringTextInputFormatter.digitsOnly,
                    LengthLimitingTextInputFormatter(6),
                  ],
                  decoration: const InputDecoration(labelText: 'Test OTP'),
                  onChanged: (_) => setState(() {}),
                ),
                FilledButton(
                  onPressed: _busy || _otp.text.length != 6 ? null : _verify,
                  child: const Text('Verify test OTP'),
                ),
                TextButton(
                  onPressed: _busy ? null : _start,
                  child: const Text('Resend test OTP (after 60 seconds)'),
                ),
                TextButton(
                  onPressed: _busy ? null : _reset,
                  child: const Text('Start over'),
                ),
              ] else ...[
                Text(
                  'Choose an ABHA journey',
                  style: theme.textTheme.titleLarge,
                ),
                const SizedBox(height: 12),
                SegmentedButton<String>(
                  segments: const [
                    ButtonSegment(value: 'link', label: Text('Link existing')),
                    ButtonSegment(
                      value: 'register',
                      label: Text('Register new'),
                    ),
                  ],
                  selected: {_journey},
                  onSelectionChanged: _busy
                      ? null
                      : (value) => setState(() {
                          _journey = value.first;
                          if (_journey == 'register' &&
                              _method == 'abha_address') {
                            _method = 'mobile';
                          }
                        }),
                ),
                const SizedBox(height: 20),
                DropdownButtonFormField<String>(
                  key: ValueKey(_journey),
                  initialValue: _method,
                  decoration: const InputDecoration(
                    labelText: 'Test authentication method',
                  ),
                  items: [
                    const DropdownMenuItem(
                      value: 'mobile',
                      child: Text('Mobile number'),
                    ),
                    const DropdownMenuItem(
                      value: 'abha_number',
                      child: Text('ABHA number'),
                    ),
                    const DropdownMenuItem(
                      value: 'aadhaar',
                      child: Text('Aadhaar'),
                    ),
                    if (_journey == 'link')
                      const DropdownMenuItem(
                        value: 'abha_address',
                        child: Text('ABHA address'),
                      ),
                  ],
                  onChanged: _busy
                      ? null
                      : (value) {
                          if (value != null) setState(() => _method = value);
                        },
                ),
                CheckboxListTile(
                  contentPadding: EdgeInsets.zero,
                  value: _consent,
                  onChanged: _busy
                      ? null
                      : (value) => setState(() => _consent = value ?? false),
                  title: const Text(
                    'I agree to run a fictional ABHA test for this profile.',
                  ),
                ),
                FilledButton(
                  onPressed: _busy || !_consent ? null : _start,
                  child: const Text('Generate test OTP'),
                ),
              ],
            ],
          ],
        ),
      ),
    );
  }
}
