import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';

import '../../../records/data/repositories/lab_report_api_repository.dart';
import '../../../records/domain/entities/lab_report.dart';

class AddProfileScreen extends StatefulWidget {
  final LabReportApiRepository repository;
  final PatientChoice? existingProfile;
  final Future<XFile?> Function(ImageSource)? pickPhoto;

  const AddProfileScreen({
    super.key,
    required this.repository,
    this.existingProfile,
    this.pickPhoto,
  });

  @override
  State<AddProfileScreen> createState() => _AddProfileScreenState();
}

class _AddProfileScreenState extends State<AddProfileScreen> {
  final _formKey = GlobalKey<FormState>();

  final _name = TextEditingController();
  final _dob = TextEditingController();
  final _conditions = TextEditingController();
  final _allergies = TextEditingController();

  String? _relationship;
  String? _gender;
  String? _bloodGroup;

  bool _saving = false;
  bool _pickingPhoto = false;
  bool _photoChanged = false;
  Uint8List? _photo;

  String? _error;
  String? _photoError;

  @override
  void initState() {
    super.initState();
    final current = widget.existingProfile;
    if (current == null) return;
    _photo = current.photoBytes;
    _name.text = current.name;
    _relationship = current.relationship;
    _gender =
        [
          'male',
          'female',
          'other',
          'prefer_not_to_say',
        ].contains(current.gender)
        ? current.gender
        : null;
    _bloodGroup =
        [
          'A+',
          'A-',
          'B+',
          'B-',
          'AB+',
          'AB-',
          'O+',
          'O-',
        ].contains(current.bloodGroup)
        ? current.bloodGroup
        : null;
    _dob.text = current.dateOfBirth?.toIso8601String().split('T').first ?? '';
    _conditions.text = current.conditions.join(', ');
    _allergies.text = current.allergies.join(', ');
  }

  @override
  void dispose() {
    _name.dispose();
    _dob.dispose();
    _conditions.dispose();
    _allergies.dispose();
    super.dispose();
  }

  Future<void> _pickDate() async {
    final now = DateTime.now();

    final selected = await showDatePicker(
      context: context,
      initialDate: DateTime.tryParse(_dob.text) ?? DateTime(now.year - 50),
      firstDate: DateTime(1900),
      lastDate: now,
    );

    if (selected != null && mounted) {
      _dob.text = selected.toIso8601String().split('T').first;
    }
  }

  List<String> _toList(String value) {
    return value
        .split(',')
        .map((item) => item.trim())
        .where((item) => item.isNotEmpty)
        .toSet()
        .toList();
  }

  Future<void> _choosePhoto(ImageSource source) async {
    if (_saving || _pickingPhoto) return;
    setState(() {
      _pickingPhoto = true;
      _photoError = null;
    });
    try {
      final picked = await (widget.pickPhoto == null
          ? ImagePicker().pickImage(
              source: source,
              maxWidth: 600,
              maxHeight: 600,
              imageQuality: 80,
              requestFullMetadata: false,
            )
          : widget.pickPhoto!(source));
      if (picked == null || !mounted) return;
      if (await picked.length() > 1024 * 1024) {
        throw const LabRequestException(
          'Choose a profile photo smaller than 1 MB.',
        );
      }
      final bytes = await picked.readAsBytes();
      if (bytes.isEmpty || bytes.length > 1024 * 1024) {
        throw const LabRequestException(
          'Choose a valid photo smaller than 1 MB.',
        );
      }
      if (!mounted) return;
      setState(() {
        _photo = bytes;
        _photoChanged = true;
      });
    } catch (_) {
      if (mounted) {
        setState(
          () => _photoError =
              'Unable to select a photo. Choose a JPG, PNG or WEBP image under 1 MB.',
        );
      }
    } finally {
      if (mounted) setState(() => _pickingPhoto = false);
    }
  }

  Future<void> _showPhotoOptions() async {
    final source = await showModalBottomSheet<ImageSource>(
      context: context,
      showDragHandle: true,
      builder: (sheet) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            ListTile(
              leading: const Icon(Icons.photo_camera_outlined),
              title: const Text('Take a photo'),
              onTap: () => Navigator.pop(sheet, ImageSource.camera),
            ),
            ListTile(
              leading: const Icon(Icons.photo_library_outlined),
              title: const Text('Choose from gallery'),
              onTap: () => Navigator.pop(sheet, ImageSource.gallery),
            ),
          ],
        ),
      ),
    );
    if (mounted && source != null) await _choosePhoto(source);
  }

  Widget _photoPicker() {
    final theme = Theme.of(context);
    final photo = _photo;
    return Column(
      children: [
        CircleAvatar(
          radius: 48,
          backgroundColor: theme.colorScheme.secondaryContainer,
          child: photo == null
              ? Icon(
                  Icons.person_outline,
                  size: 44,
                  color: theme.colorScheme.onSecondaryContainer,
                )
              : ClipOval(
                  child: Image.memory(
                    photo,
                    width: 96,
                    height: 96,
                    fit: BoxFit.cover,
                    errorBuilder: (_, _, _) =>
                        const Icon(Icons.person_outline, size: 44),
                  ),
                ),
        ),
        TextButton.icon(
          onPressed: _pickingPhoto ? null : _showPhotoOptions,
          icon: const Icon(Icons.add_a_photo_outlined),
          label: Text(
            photo == null ? 'Add profile photo' : 'Change profile photo',
          ),
        ),
        if (photo != null)
          TextButton(
            onPressed: _pickingPhoto
                ? null
                : () => setState(() {
                    _photo = null;
                    _photoChanged = true;
                    _photoError = null;
                  }),
            child: const Text('Remove photo'),
          ),
        if (_pickingPhoto) const LinearProgressIndicator(),
        if (_photoError != null)
          Text(_photoError!, style: TextStyle(color: theme.colorScheme.error)),
      ],
    );
  }

  Future<void> _save() async {
    if (_saving || _pickingPhoto || !_formKey.currentState!.validate()) {
      return;
    }

    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Review profile'),
        content: Text(
          'Name: ${_name.text.trim()}\n'
          'Relationship: $_relationship\n'
          'Date of birth: ${_dob.text}\n'
          'Gender: $_gender',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Edit'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Confirm'),
          ),
        ],
      ),
    );

    if (!mounted || confirmed != true) return;

    setState(() {
      _saving = true;
      _error = null;
    });

    try {
      final fields = <String, dynamic>{
        'full_name': _name.text.trim(),
        'date_of_birth': _dob.text,
        'gender': _gender,
        'blood_group': _bloodGroup,
        'medical_conditions': _toList(_conditions.text),
        'allergies': _toList(_allergies.text),
        if (_photoChanged)
          'photo_base64': _photo == null ? null : base64Encode(_photo!),
      };

      final existing = widget.existingProfile;
      final profile = existing == null
          ? await widget.repository.createPatientProfile({
              ...fields,
              'relationship': _relationship,
            })
          : await widget.repository.updatePatientProfile(existing.id, fields);

      if (!mounted) return;

      Navigator.pop(context, profile);
    } catch (error) {
      if (mounted) {
        setState(() => _error = labErrorMessage(error));
      }
    } finally {
      if (mounted) {
        setState(() => _saving = false);
      }
    }
  }

  Widget _dropdown(
    String label,
    List<String> values,
    String? selected,
    ValueChanged<String?> onChanged, {
    bool requiredField = false,
  }) {
    return DropdownButtonFormField<String>(
      initialValue: selected,
      decoration: InputDecoration(labelText: label),
      items: values.map((value) {
        return DropdownMenuItem(
          value: value,
          child: Text(value.replaceAll('_', ' ')),
        );
      }).toList(),
      onChanged: onChanged,
      validator: requiredField
          ? (value) => value == null ? 'Please select $label' : null
          : null,
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text(
          widget.existingProfile == null
              ? 'Add family profile'
              : 'Edit family profile',
        ),
      ),
      body: SafeArea(
        child: Form(
          key: _formKey,
          child: AbsorbPointer(
            absorbing: _saving,
            child: ListView(
              padding: const EdgeInsets.all(20),
              children: [
                _photoPicker(),
                const SizedBox(height: 20),
                Text(
                  'Personal details',
                  style: Theme.of(context).textTheme.titleLarge,
                ),

                const SizedBox(height: 20),

                TextFormField(
                  controller: _name,
                  maxLength: 150,
                  decoration: const InputDecoration(labelText: 'Full name'),
                  validator: (value) => (value ?? '').trim().length < 2
                      ? 'Enter a valid name'
                      : null,
                ),

                if (widget.existingProfile == null)
                  _dropdown(
                    'Relationship',
                    [
                      'self',
                      'father',
                      'mother',
                      'spouse',
                      'child',
                      'other_dependent',
                    ],
                    _relationship,
                    (value) => setState(() {
                      _relationship = value;
                    }),
                    requiredField: true,
                  ),

                if (widget.existingProfile != null)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const Text('Relationship'),
                    subtitle: Text(_relationship ?? ''),
                  ),

                const SizedBox(height: 16),

                TextFormField(
                  controller: _dob,
                  readOnly: true,
                  onTap: _pickDate,
                  decoration: const InputDecoration(
                    labelText: 'Date of birth',
                    suffixIcon: Icon(Icons.calendar_today),
                  ),
                  validator: (value) =>
                      (value ?? '').isEmpty ? 'Select date of birth' : null,
                ),

                const SizedBox(height: 16),

                _dropdown(
                  'Gender',
                  ['male', 'female', 'other', 'prefer_not_to_say'],
                  _gender,
                  (value) => setState(() {
                    _gender = value;
                  }),
                  requiredField: true,
                ),

                const SizedBox(height: 28),

                Text(
                  'Health information',
                  style: Theme.of(context).textTheme.titleLarge,
                ),

                const SizedBox(height: 16),

                _dropdown(
                  'Blood group (optional)',
                  ['A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-'],
                  _bloodGroup,
                  (value) => setState(() {
                    _bloodGroup = value;
                  }),
                ),

                const SizedBox(height: 16),

                TextFormField(
                  controller: _conditions,
                  decoration: const InputDecoration(
                    labelText: 'Medical conditions (optional)',
                    hintText: 'Separate multiple entries with commas',
                  ),
                  maxLines: 2,
                ),

                const SizedBox(height: 16),

                TextFormField(
                  controller: _allergies,
                  decoration: const InputDecoration(
                    labelText: 'Allergies (optional)',
                  ),
                  maxLines: 2,
                ),

                const SizedBox(height: 24),

                if (_error != null)
                  Text(
                    _error!,
                    style: TextStyle(
                      color: Theme.of(context).colorScheme.error,
                    ),
                  ),

                FilledButton(
                  onPressed: _saving || _pickingPhoto ? null : _save,
                  child: _saving
                      ? const CircularProgressIndicator()
                      : const Text('Review & Save Profile'),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
