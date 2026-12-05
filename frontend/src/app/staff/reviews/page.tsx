import { redirect } from "next/navigation";

/**
 * The review queue now lives inside the unified Staff Console
 * (`/staff/inbox`). Any old link or bookmark to `/staff/reviews` lands on the
 * authenticated console with the "Duyệt phản hồi" tab active.
 */
export default function StaffReviewsPage(): never {
  redirect("/staff/inbox?tab=reviews");
}
