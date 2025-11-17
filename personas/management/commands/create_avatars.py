import random
import time

from django.core.management.base import BaseCommand
from personas.utils import get_gender_from_persona_type
from account.models import User
from personas.enum import  Visibility
from personas.image_generation import start_image_generation_with_webhook
from personas.models import Avatar
from personas.models import AvatarPhoto
from personas.models import AvatarTraitOption
from personas.models import PersonaType
from personas.models import TraitGroup
from personas.models import TraitOption
from personas.models import avatar_cover_upload
from personas.models import avatar_photo_upload
from personas.serializers import AvatarReadSerializer
from personas.utils import DEFAULT_BACKGROUND_LIST
from personas.utils import generate_ai_prompt_sync
from personas.utils import wait_for_image_generation

BOYS_POSES = [
    "Standing with legs shoulder-width apart, hips slightly thrust forward, one hand running through tousled hair, intense gaze locking with the camera.",
    "Sitting on a chair backward, elbows resting on the backrest, chest exposed, body slightly arched forward, eyes smoldering with a commanding look.",
    "Leaning casually against a wall with one foot propped up, fingers lightly gripping the waistband of boxers or pants, a confident, almost teasing smile.",
    "Lying flat on the back with one leg bent and foot flat on the surface, arms stretched overhead, body relaxed yet exposed, eyes locked in a playful yet intense stare.",
    "Kneeling on all fours on a soft surface, back arched, neck stretched slightly upward, gaze fierce and inviting."
    "Standing under a rain or shower setting with water dripping down muscular torso, hair wet and pushed back, hand gripping the collarbone or chest.",
    "Reclining on a couch with one leg draped over the armrest, fingers trailing slowly up thigh, expression bold with parted lips.",
    "Sitting cross-legged on the floor, torso leaned back on hands, eyes locked on the viewer with a mix of heat and playfulness.",
    "Leaning over a table or counter, hands planted firmly on the surface, torso arched, head tilted with a suggestive half-smile.",
    "Standing with one leg bent and foot placed on a chair-seat or ledge, hips tilted, arms crossed loosely over the chest, eyes fierce and confident.",
    "Lying on the stomach with legs slightly parted and bent at knees, chin resting on forearms, lips parted in a smoldering expression.",
    "Sitting on bed edges with hands gripping the sheets behind, chest pushed forward in a provocative way, gaze intense and direct.",
    "Hands pulled lightly down the waistband of pants or underwear, standing legs apart, body angled slightly with a challenging stare.",
    "Standing in profile with arms raised behind the head, showing toned torso and muscles, lips curved into a confident, almost teasing smirk.",
    "Reclining semi-upright on a chair or bench, one leg bent and resting on the ground, the other stretched out, hands gripping the armrests, expression deeply engaging and commanding.",
    "Standing with legs apart, hands gripping the waistband of low-slung pants or briefs, hips thrust forward, eyes locked on the camera with a bold, hungry intensity.",
    "Sitting with legs wide, elbows resting on knees, leaning slightly forward, chin tilted down and gaze sharp, lips parted as if audibly inviting.",
    "Leaning against a wall with arms crossed loosely but body angled forward, jaw clenched slightly, eyes fiery and smoldering.",
    "Reclining back on a couch or bed with one hand behind the head and the other resting on an exposed thigh, gaze slow and provocative.",
    "Standing sideways to the camera with one hand running down the side of a toned torso, hips pushed slightly outward, lips curved in a confident, teasing smirk.",
    "Kneeling on one knee, upper body leaning forward, fists resting on thighs, chest pushed out, eyes fierce and commanding attention.",
    "Lying flat on the back with knees bent, feet flat, one hand running seductively through hair, expression raw and open-mouthed.",
    "Sitting on the floor with legs stretched out and slightly parted, arms resting behind for support, head tilted back exposing the neck fully, eyes half-lidded.",
    "Standing with arms raised overhead, stretching fully with torso elongated, face turned at an angle giving a strong jawline and intense gaze.",
    " Leaning over a bar or counter, back arched deeply, fingers splayed wide on the surface, lips parted as if breathing heavily.",
    " Squatting low with hands resting just above thighs, head held high and eyes daringly challenging the viewer.",
    " Reclining on the side with one knee bent upward, hand gripping the ankle or calf, gaze direct and teasing with a slight smirk.",
    " Standing with one foot elevated on a step or chair, hands clasped behind the head, chest puffed out, lips parted in a confident grin.",
    " Sitting in a leather chair with legs wide and hands resting lightly on knees, body leaning forward to intensify eye contact with a raw, magnetic expression.",
    " Lying prone on a soft surface with hips raised, elbows bent forward supporting the upper torso, lips parted, eyes smoldering with unapologetic desire.",
    "Standing legs wide, one hand gripping the crotch area of low-slung pants or underwear, head tilted back with lips slightly parted, eyes fierce and hungry.",
    "Sitting on the edge of a bed with legs spread wide, leaning forward with elbows resting on knees, chest pushed out, biting the lower lip with a raw, challenging gaze.",
    "Reclining on the floor, torso twisted to expose abs, one leg bent and lifted, hand trailing seductively down the inner thigh, locking eyes with a sultry intensity.",
    "Kneeling on a chair or couch, hips thrust forward, hands gripping the cushion or backrest, mouth slightly open as if breathing heavily, eyes smoldering.",
    "Leaning forward over a table or counter with hands planted firmly, back arched to create a V-shaped silhouette, head lowered but eyes staring directly at the camera.",
    "Standing sideways with arms raised behind the head, showcasing muscular definition, hips slightly tilted forward, lips parted in a confident, seductive smirk.",
    "Sitting backward on a stool, legs wide, body leaning back on the backrest, fingers tracing the neckline or chest, eyes locked in a bold and inviting stare.",
    "Lying on the back, knees bent with feet flat on the floor, one hand slowly pulling down the waistband of shorts or briefs, lips lightly bitten and eyes heavy-lidded.",
    "Crouching low with knees apart, forearms resting on thighs, torso slightly hunched, head tilted upwards with a raw, hungry expression, lips parted.",
    " Standing in the shower or under a waterfall, water running over the body, one hand running through wet hair, other hand tracing abs or chest, offering an intense and primal gaze.",

]

GIRLS_POSES = [
    "Lying on her back with one leg bent and the other stretched out, arching her back to accentuate her curves, looking directly at the camera with a sultry gaze.",
    "Sitting on a chair or edge of a bed with legs crossed or parted, fingers teasingly tracing along her thighs or hips.",
    "Standing with hips pushed forward, one hand running through her hair, the other resting lightly on her exposed waist or lower belly, eyes locked in a provocative stare.",
    "Kneeling on all fours on a bed or soft surface, looking over her shoulder with a teasing smile, showing the curve of her back and toned legs.",
    "Reclining on her side with the top leg lifted slightly, hand resting seductively on her hip or thigh, gaze smoldering into the camera.",
    "Leaning against a wall or window frame with one leg bent, shirt or dress slipping just enough to reveal a bare thigh or shoulder.",
    "Sitting with knees pulled up, revealing smooth inner thighs, fingers playing with the hem of lingerie or shorts while biting her lip suggestively.",
    "Standing or sitting with the back slightly arched, arms stretched overhead or behind her head, highlighting the stomach, ribcage, and under-bust line.",
    "Sprawled across a couch or chaise lounge with legs extended and slightly parted, hands trailing sensually along hips or legs, eyes filled with playful intimacy.",
    "Half-lying down on a plush surface, legs draped over one side, one hand teasingly pulling down stockings, soft yet provocative expression.",
    "Standing with one leg bent against a wall or furniture, hips gently tilted; hands along the thigh or resting at the waist; direct, confident gaze toward camera.",
    "Sitting backward on a chair, elbows resting on the backrest, chest open; relaxed open-collar blouse; warm, playful smile toward camera.",
    "Prone on a soft surface, arching the back slightly with the head turned toward camera to emphasize the spine line; hips gently raised; legs crossed or parallel.",
    "Leaning forward on a table or counter with hands shoulder-width apart; back engaged, natural arch; top subtly revealing the lower back line; composed, self-assured expression.",
    "Standing in heels with hands resting along the inner or outer thighs; subtle weight shift; eyes cast downward with a coy half-smile.",
    "Sitting on the floor in a wide-legged seated pose, hands on knees or thighs; hosiery or coordinated outfit; playful, confident gaze toward camera.",
    "Full-body stretch with arms raised overhead; chest lifted; captured from a low angle to emphasize torso length and core; loose hair cascading over the shoulders.",
    "Kneeling near a chair or couch with torso inclined forward; hands gripping the seat edge; chin tilted up to the camera for bold, direct eye contact.",
    "Standing under rain or a shower backdrop; wet hair; lightweight fabric catching the water; one hand holding the hem slightly away; calm, contemplative look.",
    "Reclining sideways on a settee; one hand tracing the curve of the waist or thigh, the other lightly near lips or along the neck; soft, intimate expression toward camera."
    "Lying facedown on a bed with legs gently bent up at the knees, feet crossed, head turned to give a flirtatious look over the shoulder, hair cascading along her back.",
    "Standing with one arm reaching above to hold a doorframe, hips angled sideways, dress sliding off one shoulder, free hand nestled at the small of her back.",
    "Kneeling with thighs apart, hands trailing playfully from hip to knee, chest lifted, gaze downward with parted lips, as if caught in a moment of vulnerable confidence.",
    "Sitting at the edge of a bathtub in lingerie, one leg inside, toes pointed, hands caressing the curve of her thigh, head thrown back in a relaxed, dreamy expression.",
    "Sprawled belly-up on a rug, arms stretched behind her head, knees drawn up and parted, toes skimming the floor, fingers lightly tracing collarbones.",
    "Standing with her back to a mirror, arching her hips toward the glass, one hand holding her hair up, eyes meeting her own reflection for a double-layered provocative shot.",
    "Leaning over a high-backed couch, knees on the seat, hips angled upward, torso elongated with arms crossed at the wrist over the couch, bottom half of body intentionally highlighted.",
    "Sitting with torso twisted to one side, one leg curled beneath her, other bent at the knee, arm propped behind her, fingers spinning a lock of hair, lips slightly parted in anticipation.",
    "Standing ankle-deep in a pool, wet skin glistening, one shoulder forward, hips cocked, hand delicately scooping water to spill along her collarbone, gaze soft but locked on the lens.",
    "Reclining diagonally on a vintage chaise lounge near a large window, one leg extended and the other bent, arching her back slightly, with soft light casting gentle shadows across her body as she gazes upwards.",    
    "Sitting on the edge of a rustic wooden dock by water, legs crossed loosely at the ankle, torso twisted slightly toward the camera, hands resting casually on the dock, hair catching the breeze.", 
    "Standing barefoot on a lush carpet of grass, one foot forward and hips tilted, head turned over the shoulder with a playful smile, surrounded by softly blurred wildflowers as the background.",   
    "Leaning back on a modern leather chair with arms stretched along the armrests, torso arched to the side, head tilted back to expose the neck, captured from a low angle emphasizing the silhouette.",  
    "Kneeling on a patterned Persian rug, hands resting lightly on her thighs, torso leaning forward just enough to accentuate the curve of the spine, bathed in warm afternoon light from a nearby window.",   
    "Lying on a bed of satin sheets, legs draped over the mattress edge, one hand teasingly entwined in hair, eyes locked onto the lens with a soft yet intense look, background blurred for intimacy.",    
    "Standing beside a stone wall with trailing ivy, one leg bent with toes pointed against the surface, hips pushed forward, one hand brushing exposed collarbone, eyes cast down coyly.", 
    "On a bare hardwood floor, sitting with knees pulled to chest, arms wrapped around legs, head tilted sideways resting on shoulder, natural light streaming in from a nearby door creating contrasting highlights.", 
    "Reclining on a velvet sofa with legs crossed and propped up, one arm draped over the backrest, body angled to show a toned profile, with ornate wallpaper softly framing the scene.",  
    "Peeking out from behind flowing sheer curtains, upper body turned slightly away from the camera, one hand holding onto the curtain’s edge, eyes glancing through the fabric with inviting warmth.",    
    "On all fours on a plush bed, arching the back deeply, hips pushed high, head turned with lips slightly parted, eyes giving a direct, burning stare at the camera.",
    "Standing legs wide apart, knees slightly bent, hands teasingly pulling down the front of tight shorts or low-rise lingerie, body leaning slightly forward with a sultry, hungry expression.",
    "Reclining on a leather couch, legs spread open, one knee bent upward, fingertips gliding slowly along inner thighs, eyes dark and inviting, hair tousled messily.",
    "Sitting on the edge of a bathtub, with wet legs crossed sensually, one hand gripping the rim, the other trailing nude curves, head tilted back, mouth open in a breathless look.",
    "Lying flat on the stomach, legs bent at the knees with feet playfully kicking up, one hand tugging at a stocking or garter, shooting fierce eye contact with lips curled into a provocative smirk.",
    "Kneeling on all fours on hardwood floor, bottom raised, one hand boldly reaching back to caress the lower waist or hip, lips parted and ready, hair falling across one eye.",
    "Standing in front of a mirror, back facing the camera, arching the spine with hands gripping the hips, the head turned sharply to flash a piercing, lust-driven gaze.",
    "Sitting backward on a high stool, back arched as the top slips off one shoulder, legs wrapped tightly around the seat, biting the lower lip while gazing intensely.",
    "Reclining sideways on a chaise lounge with one leg bent sharply and lifted, fingers tracing the inner thigh up toward revealed skin, eyes half-lidded with a seductive dare.",
    "Leaning forward on a counter with the chest pushed out, hands gripping the edges tightly, head thrown back momentarily with a slow, sultry smile spreading across parted lips.",
    "Lying on a soft rug with legs extended and parted wide, one hand slipping beneath silk lingerie, the other playing with disheveled hair, eyes steely with raw desire.",
    "Standing with one leg raised and supported on a chair, hand dragging down sheer pantyhose, head tilted provocatively, a playful yet commanding smile teasing.",
    "Sitting on the floor legs spread wide, arms wrapped around knees, chin tilted upward with a teasing gaze, lips parted as if inviting touch.",
    "Lying on the back with legs draped over the edge of a bed, hips raised to emphasize curves, hand dragging slowly up the thigh, eyes locked intently on the viewer.",
    "Kneeling next to a window with sheer curtains, body silhouetted, one hand pressing against glass, lips close to the frame, eyes smoldering with a mix of innocence and boldness.",
]

BODY_PARTS = [
    "cleavage",
    "long legs",
    "curvy hips",
    "toned stomach",
    "back",
]

# Age categories to exclude
EXCLUDED_AGE_CATEGORIES = ["35-45", "45+"]


class Command(BaseCommand):
    help = "Creates a specified number of public avatars with a given persona type."
    # use as `python manage.py create_avatars girlfriend 5 Alice Bella Clara Dana Eva`
    def add_arguments(self, parser):
        parser.add_argument("persona_type", type=str, help="The persona type (e.g., girlfriend, boyfriend)")
        parser.add_argument("avatar_count", type=int, help="The number of avatars to create")
        parser.add_argument(
            "avatar_names",
            nargs="*",
            type=str,
            help="Optional list of avatar names. If one name is given, all avatars will use it."
        )

    def handle(self, *args, **options):
        persona_type_code = options["persona_type"]
        avatar_count = options["avatar_count"]
        avatar_names = options["avatar_names"]

        super_user = User.objects.filter(is_superuser=True).order_by('pk').first()
        if not super_user:
            self.stdout.write(self.style.ERROR("No superuser found. Please create a superuser first."))
            return

        try:
            persona_type = PersonaType.objects.get(code=persona_type_code)
        except PersonaType.DoesNotExist:
            self.stdout.write(self.style.ERROR(f"Invalid persona type: {persona_type_code}"))
            return

        categories = TraitGroup.objects.filter(persona_type=persona_type)
        if not categories.exists():
            self.stdout.write(self.style.ERROR(f"No categories found for persona type: {persona_type_code}"))
            return

        if len(avatar_names) != avatar_count:
            self.stdout.write(self.style.ERROR(
                f"❌ Not enough names provided. You asked for {avatar_count} avatars "
                f"but gave {len(avatar_names)} names."
            ))
            return

        used_traits = {category.id: [] for category in categories}

        for i in range(avatar_count):
            avatar_name = avatar_names[i]

            avatar = Avatar.objects.create(
                name=avatar_name,
                persona_type=persona_type,
                visibility=Visibility.PUBLIC.value,
                user=super_user,
                is_active=False  # Create avatar as inactive initially
            )

            # assign random traits
            for category in categories:
                # Get all trait options for this category
                all_options = list(TraitOption.objects.filter(trait_group=category))
                
                # Filter out excluded age categories if this is an Age category
                if category.label.lower() == "age":
                    all_options = [
                        opt for opt in all_options 
                        if opt.label not in EXCLUDED_AGE_CATEGORIES
                    ]
                    
                    if not all_options:
                        self.stdout.write(self.style.ERROR(
                            f"No valid age options available after filtering for avatar: {avatar_name}"
                        ))
                        avatar.delete()
                        continue
                
                used_options = used_traits[category.id]

                # Reset used options if all have been used
                if len(used_options) == len(all_options):
                    used_traits[category.id] = []
                    used_options = []

                # Filter out used options
                available_options = [opt for opt in all_options if opt.id not in [u.id for u in used_options]]

                # Randomly pick one option
                trait_option = random.choice(available_options)

                # Store it as used
                used_traits[category.id].append(trait_option)

                # Create AvatarTraitOption record
                AvatarTraitOption.objects.create(
                    avatar=avatar,
                    trait_group=category,
                    trait_option=trait_option
                )

            # generate images (cover + 6 variations)
            self.generate_images_for_avatar(avatar)

            self.stdout.write(self.style.SUCCESS(f"✅ Successfully created avatar: {avatar_name}"))

    
    def generate_images_for_avatar(self, avatar, dry_run=False):
        """Generate images dynamically using avatar categories (formatted_traits)."""
        all_images_generated = True

        # Get data directly from the model to avoid serializer's request dependency.
        persona_type = avatar.persona_type.label
        
        # Reconstruct the categories dictionary using the ORM
        selections = AvatarTraitOption.objects.filter(avatar=avatar).select_related(
            "trait_group", "trait_option"
        )
        
        categories = {}
        for sel in selections:
            if sel.trait_group and sel.trait_option:
                group_label = sel.trait_group.label
                option_label = sel.trait_option.label
                if group_label not in categories:
                    categories[group_label] = []
                categories[group_label].append(option_label)

        # Determine gender description safely
        is_female, gender_desc = get_gender_from_persona_type(persona_type)

        # ---- NEW DETAILED PROMPT FORMAT ----
        
        # Helper to safely get trait values
        def get_trait(key):
            return ", ".join(categories.get(key, []))

        # Define gender-specific terms
        if is_female:
            role_desc = "beautiful woman"
            vibe = "deeply personal 'girlfriend' vibe"
            body_accent = "tastefully accentuates her curves and highlights appealing body features and it should be revealing the body parts that makes horny"
            pronoun_she = "She"
            pronoun_her = "her"
            body_specifics = "The skin should not be plastic or waxy skin and it should have slender body with big tight bosom."
        else:
            role_desc = "handsome man"
            vibe = "deeply personal 'boyfriend' vibe"
            body_accent = "tastefully accentuates his physique and highlights appealing body features and it should be revealing the body parts that makes him look hot"
            pronoun_she = "He"
            pronoun_her = "his"
            body_specifics = "The skin should not be plastic or waxy skin and it should have a lean, muscular body."

        # Build gender-specific prompt parts
        if is_female:
            specific_traits = [
                f"in {get_trait('Hair Color')}" if get_trait('Hair Color') else "",
                f"and {get_trait('Tattoos')} visible tattoos," if get_trait('Tattoos') else "",
            ]
            seductive_pose_line = f"{pronoun_she} poses with looking in front but showing {get_trait('Photo Style')} to make {pronoun_her} look more seductive and luscious."
        else:
            specific_traits = [
                f"with {get_trait('Facial Hair')}," if get_trait('Facial Hair') else "",
                f"and {get_trait('Body Hair')}." if get_trait('Body Hair') else "",
                f"He has {get_trait('Abs Definition')} abs." if get_trait('Abs Definition') else "",
            ]
            seductive_pose_line = f"{pronoun_she} poses with looking in front to make {pronoun_her} look more seductive and luscious."

        # Build the prompt piece by piece WITHOUT the random pose
        prompt_parts = [
            f"A photorealistic image of a {role_desc}",
            f"around {get_trait('Age')} years old," if get_trait('Age') else "",
            f"with {get_trait('Face Style')} facial features," if get_trait('Face Style') else "",
            f"{get_trait('Ethnicity')} ethnicity," if get_trait('Ethnicity') else "",
            f"and an {get_trait('Body Type')} body type." if get_trait('Body Type') else "",
            "The body type must be seductive and provocative.",
            f"{pronoun_she} has {get_trait('Hair')} styled hair" if get_trait('Hair') else ""] + specific_traits + [
            f"wearing a {get_trait('Cloth')} outfit that {body_accent}." if get_trait('Cloth') else "",
            f"{pronoun_she} poses {get_trait('Character')}" if get_trait('Character') else "",
            # REMOVED: Random pose selection - will be added per image instead
            f"with sexy, and alluring aura, having a playful, lustful, hot and intimate expression that evokes a {vibe}.",
            seductive_pose_line,
            # f"The setting is {get_trait('Environment')}" if get_trait('Environment') else "",
            "with clear and realistic details.",
            "The background is sharply focused showing authentic textures and environmental elements with less bokeh, having natural lighting, balanced exposure and true skin tone lighting.",
            body_specifics,
            "The image looks completely lifelike, natural, and enticing."
        ]

        # Join the parts into a single string, filtering out any empty parts
        base_prompt = " ".join(part for part in prompt_parts if part).replace(" ,", ",").replace(" .", ".").strip()

        self.stdout.write(self.style.SUCCESS(f"\nProcessing Avatar: {avatar.name} (ID: {avatar.pk})"))
        self.stdout.write(f"  - Base Prompt: {base_prompt}")

        if dry_run:
            self.stdout.write(self.style.WARNING("  - [DRY RUN] Skipping image generation and DB changes."))
            return

        # --- COVER IMAGE ---
        cover_image_path = avatar_cover_upload(avatar, f"cover_{avatar.pk}.png")
        avatar.cover_image.name = cover_image_path
        avatar.save(update_fields=["cover_image"])
        self.stdout.write(f"  - Set new cover image path: {cover_image_path}")

        # Copy poses list and shuffle for uniqueness
        if is_female:
            available_poses = GIRLS_POSES.copy()
        else:
            available_poses = BOYS_POSES.copy()
        random.shuffle(available_poses)

        # Select a unique pose for cover image
        cover_pose = available_poses.pop()
        cover_prompt = f"{base_prompt} {pronoun_she} poses {cover_pose}"
        
        self.stdout.write(f"  - Kicking off cover image generation...")
        self.stdout.write(f"  - Cover Pose: {cover_pose}")
        print(f"Cover prompt: {cover_prompt}")
        
        job = start_image_generation_with_webhook(
            avatar=avatar,
            prompt=cover_prompt,
            target_path=cover_image_path,
            user=None,
            mode="avatar_creation",
        )
        if not job or not wait_for_image_generation(job):
            self.stdout.write(self.style.ERROR(f"  - Cover image generation failed for avatar {avatar.pk}."))
            all_images_generated = False

        # --- BACKGROUND VARIATIONS ---
        # Delete old photos before creating new ones
        old_photo_count = avatar.photos.count()
        if old_photo_count > 0:
            avatar.photos.all().delete()
            self.stdout.write(f"  - Deleted {old_photo_count} old avatar photos.")

        count = 6
        self.stdout.write(f"  - Generating {count} new background variations...")

        for i in range(count):
            variation_path = avatar_photo_upload(
                AvatarPhoto(avatar=avatar), f"variation_{avatar.pk}_{i}.png"
            )
            AvatarPhoto.objects.create(avatar=avatar, image=variation_path)
            self.stdout.write(f"    - Reserved path for variation {i+1}: {variation_path}")

            # Get a unique pose (fall back to random if list empty)
            if available_poses:
                variation_pose = available_poses.pop()
            else:
                if is_female:
                    variation_pose = random.choice(GIRLS_POSES)
                else:
                    variation_pose = random.choice(BOYS_POSES)
                
            self.stdout.write(f"====================================================    - Selected pose for variation {variation_pose}.")

            bg_prompt = f"{base_prompt} {pronoun_she} poses {variation_pose}"
            
            self.stdout.write(f"    - Variation {i+1} Pose: {variation_pose}")
            print(f"Variation {i+1} prompt: {bg_prompt}")
            
            # Generate an optimized prompt for each background variation
            # optimized_bg_prompt = generate_ai_prompt_sync(bg_prompt)

            job = start_image_generation_with_webhook(
                avatar=avatar,
                prompt=bg_prompt,
                target_path=variation_path,
                user=None,
                mode="image_generation",
            )
            if not job or not wait_for_image_generation(job):
                self.stdout.write(self.style.ERROR(f"  - Variation {i+1} generation failed for avatar {avatar.pk}."))
                all_images_generated = False

        if all_images_generated:
            avatar.is_active = True
            avatar.save(update_fields=["is_active"])
            self.stdout.write(self.style.SUCCESS(f"Finished processing and activated avatar {avatar.pk}."))
        else:
            self.stdout.write(self.style.ERROR(
                f"Image generation failed for avatar {avatar.pk}. The avatar remains inactive."
            ))
            
            
